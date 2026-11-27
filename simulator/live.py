"""The live world: a scenario on a fresh local testnet, through the real doors.

It deploys the full local system as the demo does (deployments/full-local.json,
demo/common.py), funds each app's budget as its Broker deposit, starts one
unmodified orchestrator per node with its own runner file and face, one
signer per app, the node's discovery service given the run's list, the
keeper, and the explorer with a labels file naming every account. Each
delegator gets a key and its LPT and bonds to the node it starts on, with
lp2-stake, before the file's round 1. Each app
is Builder Core embedded, with no usage source and a selection policy that
offers only the node its act names. Rounds are the chain's: the keeper
starts each one once its blocks have passed.

This is the one module of the simulator that starts processes or reads the
chain; the others take what it reads.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import scenario
import upstream
from world import Job, NodeView, OfferView, RoundRead, View

sys.path.insert(0, str(upstream.ROOT / "demo"))
import common as c  # noqa: E402

DEPLOYMENT = "full-local.json"
c.use(DEPLOYMENT)
# The run's processes, keys and logs: the demo's layout, in the simulator's cache.
c.RUN = upstream.CACHE / "live"
c.RPC_FILE = c.RUN / "rpc-url"

# Each runner a scenario's capability may name: the example app and the path a job calls.
RUNNERS = {"hello-world": ("hello-world/runner.py", "/hello")}
# Accounts the run makes for itself; a participant may not take their names.
RESERVED = {"deployer", "Treasury", "Keeper", "G", "Upgrader", "Pauser", "Claims", "StakeLedger"}
ROUND_WAIT = 240   # seconds: the most a round of 50 one-second blocks should take to end
EXPLORER_WAIT = 120
# A test fault, never set by a scenario file: LP2_SIMULATOR_TEST_FAULT=advertise-at-price:<node>/<capability>
# has that node advertise that offer at exactly its price, not one less, so a job
# sends one ticket more than its price: the run must end SETTLED_OVER_BOOKED.
TEST_FAULT = "LP2_SIMULATOR_TEST_FAULT"
STAND_INS = ("An earmark of one ticket face for each node, beside the budget",
             "The hello-world runner example serves every capability",
             "cost_micro_usdc, the file's assumed cost of a job",
             "Builder Core with no usage source: its cost record stays pending")


def wait(what: str, ready, seconds: float, every: float = 1.0):
    end = time.time() + seconds
    while time.time() < end:
        got = ready()
        if got:
            return got
        time.sleep(every)
    raise c.Failed(f"timed out after {seconds:.0f} s waiting for {what}")


def get_json(url: str):
    try:
        with urllib.request.urlopen(url, timeout=10) as r:
            return json.loads(r.read())
    except (urllib.error.URLError, ConnectionError, OSError, ValueError):
        return None


def test_fault(s: scenario.Scenario) -> tuple[str, str] | None:
    """The (node, capability) LP2_SIMULATOR_TEST_FAULT names, or None when it is unset."""
    value = os.environ.get(TEST_FAULT, "")
    if not value:
        return None
    kind, _, target = value.partition(":")
    node, _, capability = target.partition("/")
    if kind != "advertise-at-price" or not any(o.name == node and any(x.capability == capability for x in o.offers)
                                               for o in s.orchestrators):
        raise scenario.ScenarioError(scenario.UNKNOWN_NAME, value, f"{TEST_FAULT} names no fault of an offer in the file")
    return node, capability


def usd(micro: int) -> str:
    """micro-USDC as the runner file's USD price, exactly."""
    return f"{micro // 10**6}.{micro % 10**6:06d}"


class OnlyNode:
    """Builder Core's selection policy: only the runners of the node the act names."""

    def __init__(self):
        self.url: str | None = None

    def order(self, candidates, request):
        return [r for r in candidates if r.orchestrator_url == self.url]


class LiveWorld:
    def __init__(self, s: scenario.Scenario, say=print):
        self.s, self.say = s, say
        for name in self.names():
            if name in RESERVED:
                raise scenario.ScenarioError(scenario.DUPLICATE_NAME, name, "the run's own account has this name")
        for capability, runner in s.capabilities.items():
            if runner not in RUNNERS:
                raise scenario.ScenarioError(scenario.UNKNOWN_NAME, capability, f"no runner is named {runner}")
        self.at_price = test_fault(s)
        self.loop = asyncio.new_event_loop()
        self.stack = contextlib.AsyncExitStack()
        self.engines: dict[str, tuple] = {}
        self.chain_round = 0
        self.ended_block = 0

    # --- setup ----------------------------------------------------------------

    def ports(self) -> None:
        base = c.BASE + 100
        for i, o in enumerate(self.s.orchestrators):
            c.PORT[f"orch-{o.name}"], c.PORT[f"orch-{o.name}-metrics"] = base + 2 * i, base + 2 * i + 1
        for i, a in enumerate(self.s.apps):
            c.PORT[f"signer-{a.name}"], c.PORT[f"signer-{a.name}-metrics"] = base + 100 + 2 * i, base + 101 + 2 * i
        c.PORT["sim-runner"], c.PORT["sim-discovery"], c.PORT["sim-discovery-metrics"] = base + 200, base + 201, base + 202

    def url(self, node: str) -> str:
        return f"http://127.0.0.1:{c.PORT[f'orch-{node}']}"

    def start(self) -> dict:
        """Start everything; what run.json records of it."""
        s = self.s
        self.ports()
        c.open_log()
        c.preflight(["chain", "explorer", "sim-runner", "sim-discovery", "sim-discovery-metrics",
                     *[k for k in c.PORT if k.startswith(("orch-", "signer-"))]], docker=False)
        node_bin = c.fetch_node()
        c.build_ours()
        runners = upstream.source("runner_examples")
        discovery = upstream.discovery()
        c.start_chain()
        pw = c.RUN / "pw"
        pw.write_text(os.urandom(16).hex())
        pw.chmod(0o600)
        self.keys = {}
        for who in ("deployer", "Treasury", "Keeper", *self.names()):
            c.new_key(who)
            if who not in ("deployer", "Treasury"):
                self.keys[who] = c.keystore(who, pw)
        c.deploy_system(c.FULL)
        self.say(f"  local chain {c.RPC}; contracts deployed ({DEPLOYMENT})")

        for o in s.orchestrators:
            c.send(c.KEY[o.name], c.C["Registry"], "register()")
            wei = o.self_stake_lpt * scenario.LPT_WEI
            if wei:
                c.send(c.KEY["deployer"], c.C["TestLPT"], "transfer(address,uint256)", c.ADDR[o.name], wei)
                self.stake(o.name, "bond", c.ADDR[o.name], str(wei))
        for d in s.delegators:
            wei = d.lpt * scenario.LPT_WEI
            c.send(c.KEY["deployer"], c.C["TestLPT"], "transfer(address,uint256)", c.ADDR[d.name], wei)
            self.stake(d.name, "bond", c.ADDR[d.start_on], str(wei))
        for a in s.apps:
            for i, o in enumerate(s.orchestrators):
                c.fund(a.name, a.budget_micro_usdc if i == 0 else 0, o.face_micro_usdc, o.name)
        setup_round = c.current_round()
        held = f"; {len(s.delegators)} delegator(s) bonded" if s.delegators else ""
        self.say(f"  in chain round {setup_round}: {', '.join(o.name for o in s.orchestrators)} registered and bonded;"
                 f" {', '.join(a.name for a in s.apps)} funded{held}")

        c.start("runner", [sys.executable, str(upstream.HERE / "hello.py"), str(runners / RUNNERS["hello-world"][0]),
                           str(c.PORT["sim-runner"])])
        for o in s.orchestrators:
            self.start_orchestrator(o, node_bin, pw)
        nodes = [c.PORT[f"orch-{o.name}"] for o in s.orchestrators]
        for a in s.apps:
            c.start_signer(a.name, node_bin, self.keys[a.name], pw, c.PORT[f"signer-{a.name}"],
                           c.PORT[f"signer-{a.name}-metrics"], nodes)
        config = c.RUN / "discovery.toml"
        config.write_text(f'Listen = "127.0.0.1:{c.PORT["sim-discovery"]}"\n'
                          f'MetricsListen = "127.0.0.1:{c.PORT["sim-discovery-metrics"]}"\n'
                          f'Nodes = [{", ".join(json.dumps(self.url(o.name)) for o in s.orchestrators)}]\n'
                          'Grants = ["127.0.0.1"]\nRefreshInterval = "1s"\n')
        c.start("discovery", [str(discovery), "--config", str(config)])
        self.discovery_url = f"http://127.0.0.1:{c.PORT['sim-discovery']}/discovery"
        wait("the discovery service to list every offer", lambda: self.listed() == self.offered(), 60)
        accounts = {n: c.ADDR[n] for n in self.names()}
        labels = c.RUN / "labels.json"
        labels.write_text(json.dumps({"scenario": s.name, "accounts": {addr: {"name": n, "simulated": True}
                                                                        for n, addr in accounts.items()}}))
        c.start("explorer", [str(c.RUN / "bin" / "lp2-explorer"), "--rpc-url", c.RPC,
                             "--controller-address", c.C["Controller"], "--parameters-address", c.C["Parameters"],
                             "--stake-ledger-address", c.C["StakeLedger"], "--claims-address", c.C["Claims"],
                             "--usdc-address", c.C["MockUSDC"], "--lpt-address", c.C["TestLPT"], "--first-block", "0",
                             "--index-dir", str(c.RUN / "explorer-index"), "--listen", f"127.0.0.1:{c.PORT['explorer']}",
                             "--labels", str(labels), "--requests-per-second", "500"])
        self.loop.run_until_complete(self.open_engines())
        c.start("keeper", [str(c.RUN / "bin" / "lp2-keeper"), "--rpc-url", c.RPC, "--keystore-file", str(self.keys["Keeper"]),
                           "--keystore-password-file", str(pw), "--controller-address", c.C["Controller"],
                           "--claims-address", c.C["Claims"], "--poll", "1s"])
        # A bond counts from the round after the one it was made in: the file's
        # round 1 is the first in which every starting bond counts.
        first = setup_round + 1
        wait(f"chain round {first}", lambda: c.current_round() >= first, ROUND_WAIT)
        if c.current_round() != first:
            raise c.Failed(f"chain round {c.current_round()} began before the run could start in round {first}")
        self.chain_round = self.first = first
        self.say(f"  explorer on http://127.0.0.1:{c.PORT['explorer']}/, keeper running; the file's round 1 is chain round {first}")
        fault = [f"Test fault: {self.at_price[0]} advertises {self.at_price[1]} at exactly its price"] if self.at_price else []
        return {"first_chain_round": first, "accounts": accounts,
                "orchestrators": {o.name: {"face_micro_usdc": o.face_micro_usdc,
                                           "advertised_micro_usdc": {x.capability: self.advertised(o.name, x) for x in o.offers}}
                                  for o in s.orchestrators},
                "stand_ins": [x["stand_in"] for x in c.MANIFEST["stand_ins"]] + list(STAND_INS) + fault,
                "node": c.MANIFEST["node"]["commit"]}

    def names(self) -> list[str]:
        """Every participant of the file, in its order: nodes, apps, delegators."""
        s = self.s
        return [o.name for o in s.orchestrators] + [a.name for a in s.apps] + [d.name for d in s.delegators]

    def stake(self, who: str, *argv: str) -> None:
        out = c.sh([str(c.RUN / "bin" / "lp2-stake"), "--rpc-url", c.RPC, "--keystore-file", str(self.keys[who]),
                    "--keystore-password-file", str(c.RUN / "pw"), "--stake-ledger-address", c.C["StakeLedger"],
                    "--claims-address", c.C["Claims"], "--registry-address", c.C["Registry"],
                    "--lpt-address", c.C["TestLPT"], "--controller-address", c.C["Controller"], *argv])
        if not out.splitlines() or not out.splitlines()[-1].startswith("sent:"):
            raise c.Failed(f"lp2-stake {argv[0]} as {who}: {out[-300:]}")
        c.receipt(out.splitlines()[-1].split("tx ")[-1].rstrip(")"))

    def advertised(self, node: str, offer: scenario.Offer) -> int:
        """What the node advertises for the offer: its price less one, or the price itself under the test fault."""
        return offer.price_micro_usdc if self.at_price == (node, offer.capability) else offer.advertised_micro_usdc

    def start_orchestrator(self, o: scenario.Orchestrator, node_bin: Path, pw: Path) -> None:
        """The unmodified orchestrator for node o: a runner file with one entry
        per offer, each at its price less one, and o's face."""
        price, chain = c.MANIFEST["price"], c.MANIFEST["chain"]
        d = c.RUN / f"orchestrator-{o.name}"
        d.mkdir(exist_ok=True)
        rport = c.PORT["sim-runner"]
        (d / "runners.toml").write_text("".join(f"""[[Runners]]
ID = "{x.capability}"
RunnerURL = "http://127.0.0.1:{rport}"
App = "{x.capability}"
Mode = "single-shot"
Status = "ready"
Capacity = {x.capacity}
HealthURL = "http://127.0.0.1:{rport}/health"
HealthCode = 200
[Runners.PriceInfo]
Price = {usd(self.advertised(o.name, x))}
Currency = "USD"
Unit = "fixed"
""" for x in o.offers))
        port, metrics = c.PORT[f"orch-{o.name}"], c.PORT[f"orch-{o.name}-metrics"]
        c.start(f"orchestrator-{o.name}", [
            str(node_bin / "livepeer-orchestrator"), "--config=", "--network", "lp2-demo", "--data-dir", str(d),
            "--listen", f"127.0.0.1:{port}", "--metrics-listen", f"127.0.0.1:{metrics}",
            "--runner-config", str(d / "runners.toml"), "--runner-grants", "127.0.0.1",
            "--health-grants", f"127.0.0.1:{rport}", "--keystore-file", str(self.keys[o.name]),
            "--keystore-password-file", str(pw), "--rpc-url-file", str(c.RPC_FILE),
            "--chain-id", str(chain["chain_id"]), "--controller-address", c.C["Controller"],
            "--redeemer-db", str(d / "payments.sqlite"), "--wei-per-usd", price["wei_per_usd"],
            "--ticket-face-value", str(o.face_micro_usdc), "--ticket-win-prob", price["ticket_win_prob"]], cwd=d)
        c.wait_up(f"orchestrator-{o.name}", metrics)

    def offered(self) -> set:
        return {(o.name, x.capability, self.advertised(o.name, x)) for o in self.s.orchestrators for x in o.offers}

    def listed(self) -> set:
        """Each (node, capability, advertised price) the discovery service lists now."""
        doc = get_json(self.discovery_url) or []
        by_url = {self.url(o.name): o.name for o in self.s.orchestrators}
        return {(by_url.get(e.get("address")), r["app"], (r.get("price_info") or {}).get("price"))
                for e in doc for r in e.get("runners") or []}

    async def open_engines(self) -> None:
        from livepeer_builder import ActorContext, BuilderEngine, EngineSettings
        from livepeer_builder.runtime.assembly import EngineSupply
        # One at a time: two engines created at once in one process failed on their schema.
        for a in self.s.apps:
            policy = OnlyNode()
            settings = EngineSettings(
                database_url=f"sqlite+aiosqlite:///{c.RUN / f'builder-{a.name}.db'}",
                discovery_url=self.discovery_url, signer_url=f"http://127.0.0.1:{c.PORT[f'signer-{a.name}']}",
                max_paid_attempts=1, allocation_mode="per_application", shared_payment_key=f"local-{a.name}",
                shared_allocation_id=None, cost_sync_interval_s=3600)
            engine = await self.stack.enter_async_context(
                await BuilderEngine.create(settings, supply=EngineSupply(selection=policy, usage_source=None)))
            actor = ActorContext(actor_id=a.name, permissions=frozenset({"discover", "jobs.run", "jobs.read", "costs.read"}))
            for _ in range(60):
                if {o.app for o in engine.discovery.offerings()} >= set(a.demand).union(*(d for _, d in a.demand_from)):
                    break
                await asyncio.sleep(0.5)
            self.engines[a.name] = (engine, actor, policy)

    # --- the world --------------------------------------------------------------

    def settled(self, chain_round: int) -> tuple[dict, dict]:
        fees, settled = {}, {}
        for x in c.settlements():
            if x["round"] != chain_round:
                continue
            node, payer = c.name(x["node"]), c.name(x["payer"])
            fees[node] = fees.get(node, 0) + x["gross"]
            mine = settled.setdefault(payer, {})
            mine[node] = mine.get(node, 0) + x["gross"]
        return fees, settled

    def stakes(self, chain_round: int) -> dict[str, int]:
        nodes = [o.name for o in self.s.orchestrators]
        got = c.calls([(c.C["StakeLedger"], "stakeAt(address,uint256)", (c.ADDR[n], chain_round)) for n in nodes])
        return dict(zip(nodes, got))

    def view(self, name: str) -> View:
        doc = get_json(self.discovery_url) or []
        by_url = {self.url(o.name): o.name for o in self.s.orchestrators}
        offers: dict[str, dict] = {}
        for e in doc:
            node = by_url.get(e.get("address"))
            for r in e.get("runners") or []:
                price = (r.get("price_info") or {}).get("price")
                if node and price is not None:
                    # convention 2: a node advertises its price less one
                    offers.setdefault(node, {})[r["app"]] = OfferView(int(price) + 1, r.get("capacity") or 0)
        fees, _ = self.settled(self.chain_round - 1)
        stake = self.stakes(self.chain_round)
        nodes = {n: NodeView(offers.get(n, {}), fees.get(n, 0), stake[n]) for n in stake}
        deposit = c.call(c.C["Broker"], "getSenderInfo(address)", c.ADDR[name]) if name in self.engines else 0
        return View(self.chain_round - self.first + 1, nodes, {"deposit_micro_usdc": deposit})

    def apply(self, act: Job) -> dict:
        """What came of one job: its outcome, Builder Core's failure kind when
        it did not succeed, and what it booked."""
        if act.to is None:
            return {"outcome": "refused", "code": "no_offering", "booked_micro_usdc": 0}
        return self.loop.run_until_complete(self.job(act))

    async def job(self, act: Job) -> dict:
        from livepeer_builder import JobRequest
        from livepeer_builder.errors import JobFailed
        engine, actor, policy = self.engines[act.who]
        policy.url = self.url(act.to)
        try:
            job = (await engine.jobs.run(actor, JobRequest(app=act.capability, path=RUNNERS[self.s.capabilities[act.capability]][1],
                                                           payload={"name": act.who}))).job
        except JobFailed as failed:
            job = failed.job
        paid = any(a.payment_sent for a in job.attempts)
        code = None if job.state == "succeeded" else (job.failure.kind if job.failure else job.state)
        return {"outcome": "succeeded" if code is None else "refused", "code": code,
                "booked_micro_usdc": act.price_micro_usdc if paid else 0}

    def end_round(self) -> RoundRead:
        """Wait for the chain round to end, then read it: the chain's
        settlements and stakes, and the explorer's figures for it."""
        r = self.chain_round
        wait(f"chain round {r} to end", lambda: c.current_round() > r, ROUND_WAIT)
        ended = int(c.logs(c.C["RoundClock"], "RoundStarted(uint256,uint256,bytes32)")[-1]["blockNumber"], 16)
        fees, settled = self.settled(r)
        stake = self.stakes(r)
        self.ended_block = ended
        self.chain_round = r + 1
        return RoundRead(r, fees, stake, settled, self.explorer_round(r, ended))

    def explorer_round(self, r: int, block: int) -> dict:
        """The explorer's fees, stake and eligible reward for each node in chain
        round r, and its capped amount, read at `block` or later; a figure it
        did not show is null."""
        port = c.PORT["explorer"]

        def read():
            doc = get_json(f"http://127.0.0.1:{port}/rounds/{r}.json")
            if not doc or doc.get("block") is None or doc["block"] < block or doc.get("nodes") is None:
                return None
            if doc.get("computed") is None or doc["computed"].get("capped_wei") is None:
                return None
            return doc
        try:
            doc = wait(f"the explorer's round {r} at block {block}", read, EXPLORER_WAIT, every=2)
        except c.Failed as e:
            self.say(f"  {e}")
            return {"fees_micro_usdc": {}, "stake_wei": {}, "eligible_wei": {}, "capped_wei": None}
        names = {c.ADDR[o.name].lower(): o.name for o in self.s.orchestrators}
        out = {"fees_micro_usdc": {}, "stake_wei": {}, "eligible_wei": {}, "capped_wei": doc["computed"]["capped_wei"]}
        for n in doc["nodes"]:
            name = names.get(n["address"].lower())
            if name:
                out["fees_micro_usdc"][name] = int(n["fees_usdc_micro"]) if n.get("fees_usdc_micro") is not None else None
                out["stake_wei"][name] = n.get("stake_wei")
                out["eligible_wei"][name] = (n.get("computed") or {}).get("eligible_wei")
        return out

    def chain_totals(self) -> dict:
        """From one read of the Broker's settlements: the number of FeeSettled
        and the settled total for each payer and node, and the gas the
        settlement transactions used, from one receipt each."""
        by = {}
        txs = []
        for x in c.settlements():
            pair = by.setdefault((c.name(x["payer"]), c.name(x["node"])), [0, 0])
            pair[0] += 1
            pair[1] += x["gross"]
            if x["tx"] not in txs:
                txs.append(x["tx"])
        gas = sum(int(c.receipt(tx)["gasUsed"], 16) for tx in txs)
        return {"by_payer_node": by, "transactions": len(txs), "gas": gas}

    def finish(self) -> dict:
        """What the explorer showed at the end: the block its index reached
        beside the block the last round ended at, and the name it shows for
        each account it lists."""
        port = c.PORT["explorer"]
        target = self.ended_block

        def caught_up():
            doc = get_json(f"http://127.0.0.1:{port}/network.json")
            return doc if doc and doc.get("block") is not None and doc["block"] >= target else None
        with contextlib.suppress(c.Failed):
            wait(f"the explorer's index to reach block {target}", caught_up, EXPLORER_WAIT, every=2)
        network = get_json(f"http://127.0.0.1:{port}/network.json") or {}
        pages = [("/orchestrators.json", "orchestrators"), ("/apps.json", "apps")]
        # Each node's page lists its holders.
        pages += [(f"/orchestrators/{c.ADDR[o.name]}.json", "holders") for o in self.s.orchestrators]
        names = {}
        for path, key in pages:
            for row in (get_json(f"http://127.0.0.1:{port}{path}") or {}).get(key) or []:
                for n in self.names():
                    if row.get("address", "").lower() == c.ADDR[n].lower():
                        names[n] = row.get("label")
        return {"block": network.get("block") or 0, "chain_block": target, "names": names}

    def close(self) -> None:
        with contextlib.suppress(Exception):
            self.loop.run_until_complete(self.stack.aclose())
        self.loop.close()
        c.cleanup()
