# Candidate: buy-and-bond

This is not a rule. No contract implements it, and its figures rest on
one implementation, the calculator.

Origin: `Placeholder`: ours, in full. Delivery: none of the rulebook's;
only the calculator computes it. Rests on: R-03, R-15, R-16, R-24, R-25,
R-28, used as written except where it departs.

**The paper says.** What the network's share buys is burned in full
(pp. 6, 7, 12), and rewards are not paid for by recycling LPT bought back
(p. 6). A lower burn share may instead pay nodes and their delegators
(p. 9). Nowhere is what is bought bonded.

Departs from: R-16 rule 7 (the burn of a buy), R-28 rule 1 (`burned`)
and rule 6 (the supply falls by what a buy burns), R-03 (the network's
share is held with no record of whose fee it was). Replaces the steps
`network-share-held` and `burn-share-placed`. All else is the rulebook's.

**We compute.** Amounts are integers and every division floors.

1. **Owed.** Each registered node n has owed(n), in µUSDC, 0 at first.
   When a ticket is redeemed for n, the network's part of it (R-03) is
   added to owed(n) as it joins what the network holds. W is the sum of
   owed over all nodes.
2. **The buy** runs as R-16 says, unchanged: when, the price, the bound,
   the amount, the refusals. It spends usdcIn of held, what the network
   holds before it, and receives B.
3. **Bonded, not burned.** taken = floor(B x b / 10^6), b being group
   8's burn share for the round (R-25), read here as the share bonded.
   Nothing is burned and the supply does not fall. Each node with owed
   above 0 is bonded q(n) = floor(taken x owed(n) / W), held by the
   node's own address, in the buy's transaction. It is an ordinary bond
   (R-15): it counts from the next round, earns its part of the node's
   pots (R-24), and may be unbonded. taken less the sum of q goes to the
   treasury: all of taken when no node is owed, and nothing is divided.
4. **Owed falls.** owed(n) falls by floor(owed(n) x usdcIn / held). A
   buy that spends all that is held leaves every owed at 0. A buy the
   bound cut short leaves the rest owed, so those fees still bond to the
   node that earned them.
5. **The rest** of what is bought, B less taken, is R-28's pool,
   unchanged. No refusal code is added.

Limits. owed is a weight and not a balance: nobody can withdraw it. W
can pass what is held: each buy that leaves something held can add less
than 1 µUSDC for each node to the gap, which carries from buy to buy
until one spends all that is held. A fee can so keep a
little weight after its USDC is spent. A bought bond made by the one buy
after a run's last round counts in no round of that run.

**Paying yourself.** In `bond-by-fees` S paid itself 250 USDC. 125
returned at once, and the other 125 bought S 24.900174525997580412 LPT
of its own bond (about 124.50 USDC at the pool's 5 USDC per LPT), which it may unbond and
withdraw 21 rounds later. Under the rulebook that 125 is gone: the paper
has a node that fabricates fees pay half of them into the buyback
(p. 9). Here the cost falls to the pool's fee and the price the buy
moved. The stake cap (p. 3) still caps what such a node is minted, and a
bought bond raises its cap. That the cap leans on the cost is our
reading.

**Example.** `bond-by-fees`: `ledger-bought-split`'s cast with no change
of the split. In round 8 X, Y, Z and S have 100, 50, 600 and 250 USDC of
fees at a node cut of 500,000, so they are owed 50, 25, 300 and 125
USDC; W and held are 500. The buy spends 500 USDC for
99,600,698,103,990,321,649 wei. X is bonded 9,960,069,810,399,032,164,
Y 4,980,034,905,199,516,082, Z 59,760,418,862,394,192,989 and S
24,900,174,525,997,580,412; 2 wei go to the treasury; 0 is burned and
every owed is 0. In round 9 X counts 11,960,069,810,399,032,164, Y
9,980,034,905,199,516,082, Z 152,760,418,862,394,192,989 and S
24,900,174,525,997,580,412, where round 8 counted 2, 5, 93 and 0 LPT.
`bond-with-cuts`: the same at the split `ledger-bought-split` announces,
600,000, 250,000 and 250,000. taken is 59,760,418,862,394,192,989: X
5,976,041,886,239,419,298, Y 2,988,020,943,119,709,649, Z
35,856,251,317,436,515,793, S 14,940,104,715,598,548,247 and 2 wei to
the treasury. The other 39,840,279,241,596,128,660 is R-28's pool,
divided as that example divides it: 9,960,069,810,399,032,165 to the
treasury, which so receives 9,960,069,810,399,032,167 in all,
9,960,069,810,399,032,165 to the validators and
19,920,139,620,798,064,330 to the nodes.
`bond-rollover`: A and B have 40 and 80 USDC of fees in round 3, owed
20,000,000 and 40,000,000 µUSDC. A buy the bound cut short spends
10,000,000 for 2 LPT: A 666,666,666,666,666,666, B
1,333,333,333,333,333,333, 1 wei to the treasury. Owed falls by
3,333,333 and 6,666,666 to 16,666,667 and 33,333,334: W is 50,000,001
against 50,000,000 held. In round 4 C has 60 USDC of fees, owed
30,000,000, and W is 80,000,001. The buy spends all 80,000,000 held for
16 LPT: A 3,333,333,358,333,333,020, B 6,666,666,716,666,666,041, C
5,999,999,925,000,000,937, 2 wei to the treasury, and every owed is 0. A
counts 666,666,666,666,666,666 in round 4 and 4,000,000,024,999,999,686
from round 5.
`bond-price`: `buyback-two-wei` under the candidate. The buy spends the
same 6,894 µUSDC for 2 wei and 96 stay held; `burned_wei` is 0, the
supply stays 10,000,000 LPT and, no node being owed, the 2 wei are the
treasury's.

**The cases.** `examples.json`, beside this page, holds the four examples
above as cases in the shared examples' form, on the profile it names:
`bond-by-fees`, `bond-with-cuts` and `bond-rollover` of kind `ledger`,
and `bond-price` of kind `buyback`. Under this candidate a ledger case's
result gains two keys: `owed_micro_usdc`, owed(n) by node after the last
step, and `bonded_wei` in each round's entry of `bought_wei`, q(n) by
node for that round's buy. A case's `expected` states the figures worked
above and no other, so it is a part of the result: a key, a node or an
observation's field it leaves out is not stated. No case mints, so the
treasury's LPT in `lpt_wei` is what the buys gave it (3 wei in
`bond-rollover`, its two buys' 1 and 2), and the supply each case states
is the one it started with, since nothing is burned. A buyback case's
result has no place for the treasury, so `bond-price` does not state its
2 wei.

The inputs. `bond-by-fees` is `ledger-bought-split`'s steps through its
buy, without the announcement of the split, then each node's stake read
in round 9. `bond-with-cuts` is those steps with the announcement.
`bond-rollover` registers A, B and C with no stake, redeems their
tickets of 40, 80 and 60 USDC, takes its two buys as the ledger's `buy`
steps of the USDC and LPT stated, and reads A's stake in rounds 4 and 5.
`bond-price` is `buyback-two-wei`'s inputs.

**Would change it.** The owner wanting the bond locked, held by the
node's holders, or made from a share of its own; a study in which
paying yourself for stake pays.

