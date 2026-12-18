Architecture A reversal: P7 version 2 (event E7R, payment.reversed), observed 2026-06-01T14:00:00Z, after the tiny cutoff.
Injected through the payments sink by `make demo SCENE=A` and the golden tests. Version 1 and its alert candidate stay as
evidence; the payment is no longer active as of any time after the reversal was observed. `run` is stamped on injection.
