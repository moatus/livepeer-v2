# Changes to the Livepeer node

The operator image builds [livepeer/node at 4662540](https://github.com/livepeer/node/tree/46625403286b54c032c49c27ef1cc31aaf100fba)
with one [patch](../programs/container/fixed-tickets.patch). It changes
`orchestrator/registry.go` to quote the fee and
`orchestrator/payment_engine.go` to issue the matching ticket. The other
builds, including the signer and discovery service, use the upstream source.

## One ticket per fixed call or session

Upstream sets one ticket face for the whole node. The operator image
sets it per payment request so a runner can quote 1.25 for one app and
6.50 for another on the same node. The node never changes its default
ticket size while handling a request.

The entrypoint enables this with `LP2_PER_APP_TICKETS=1` only for native
runners on the testnet's fixed terms. One USD is 1,000,000 micro-USDC.
The win probability is just below one. A ticket's expected value is
therefore just under its face. To avoid asking the signer for a second
ticket, the node quotes one micro less on the payment request. The
advertised USD price and the amount redeemed both stay at the chosen
price. A 2.75 call advertises 2.75, requests 2,749,999 units and settles
one 2,750,000 ticket.

Existing runners set to 0.999999 already quote one micro less. They keep
a 1,000,000 ticket, as do new runners set to 1. Fixed prices must be
whole micro-USDC and at least two micros. The hosted gateway applies its
own spending limits. Metered work and other deployments keep upstream
behaviour. The payment contract and its division of fees are unchanged.

The [image build](../programs/container/Dockerfile) runs a
[price and renewal check](../programs/container/testdata/fixed_tickets_test.go)
against the pinned node. Remove this patch when upstream can issue one
ticket for each runner's fixed price on these terms.
