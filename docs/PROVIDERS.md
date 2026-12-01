# Provider evidence

No provider calls are part of the default reproduction.

| Provider | Executed work | Supported interpretation |
|---|---|---|
| Stripe | One test-mode run of the prototype payment path: 21 assertions, nine real HTTP requests, 200 test cents captured | Bounded behavior and reconciliation of known records. Complete admission coverage and credential isolation were not established. |
| Adyen | Official-documentation review of partial capture, cancellation and recovery; no API integration or payment test | An unresolved observation-to-terminality contract question, not a provider defect or new impossibility result. |
| Duffel | Test-environment booking probe (`scripts/validate_duffel_sandbox.py`) | Supporting travel prototype, not part of the paper's core proof or provider validation. |

Stripe cancellation is documented to prevent further charges through the named
PaymentIntent. This object-scoped contract does not inventory other objects or
activation routes. The model also restricts configuration and assumes exclusive
mediation. [Cancellation contract](https://docs.stripe.com/api/payment_intents/cancel).

Adyen documents that some technical capture failures can be repaired and
recaptured. Its initial successful CAPTURE event can precede a scheme rejection.
Our review did not establish whether cancelling an unused authorization also
disables recovery of an earlier capture modification. Nor did it establish that
such a guarantee is impossible or absent from all provider contracts.
[Capture](https://docs.adyen.com/online-payments/capture/),
[Failure handling](https://docs.adyen.com/online-payments/capture/failure-reasons).

The 60/30 EUR partial-capture example is a proposed
scenario, not an executed trace. Keep remaining provider recovery represented
as outstanding authority until qualified evidence discharges it.

The saved non-sensitive Stripe summary is
[`evidence/stripe-test-mode.json`](../evidence/stripe-test-mode.json). It is reported evidence, not independent replay of
raw private records. A processor view obtained with the same processor/key is
not an independently trusted issuer.

Provider scripts are research probes, not application onboarding or production
workflows. Do not interpret their presence as certification, UCP/AP2 interoperability,
or a proof that the provider meets every formal premise.
