# Specialist agents for gambling operators

Agents for online casinos, sportsbooks and prediction markets. They live in [`specialists/`](../specialists) and share one core. An operator chooses the agents it wants; its licences and its players' countries choose the rules.

**Where this stands:** each agent is a set of fixed rules, tested on made-up cases. None is connected to a live platform, none uses a model yet, and none has a screen. The default limits are placeholders for each operator to set. This is not legal advice.

| Agent | What it does | Who decides | Try it |
|---|---|---|---|
| VIP management | Lists who needs a reply, whose withdrawal is stuck and who is going quiet | VIP lead | `python -m specialists.vip` |
| Fraud and bonus abuse | Ties accounts to one person, and finds repeated bonuses, opposite bets and money that passes straight through | Risk lead | `python -m specialists.fraud` |
| KYC and AML | Says whether a deposit or withdrawal is clear, held or escalated | KYC reviewer | `python -m specialists.kyc` |
| MLRO support | Keeps a restricted case for each suspicion, with the deadline, the gaps and a draft report | MLRO | `python -m specialists.mlro` |
| Payments | Matches the platform's record of each payment with the provider's | Payments lead | `python -m specialists.payments` |
| Chargebacks and disputes | Says which disputes to contest, and drafts the answer from evidence on file | Payments lead | `python -m specialists.chargebacks` |
| Market integrity | Finds insider trading, wash trading, well-timed long shots and coordinated bets | Integrity lead | `python -m specialists.integrity` |
| Settlement | Proposes a market's result when its named sources agree, and checks payouts | Settlement lead | `python -m specialists.settlement` |

The last two work for a sportsbook and for a prediction market.

## Rules that hold for every agent

1. **An agent proposes and a person decides.** No agent can send a message, move money, change an account, settle a market or file a report. A signed-in person with the right role decides once, before the proposal expires, and an approval is checked against fresh facts (`core/cases.py`).
2. **Fixed rules decide, never a model.** A model may later help with wording. It won't choose an outcome.
3. **A blocked player gets no marketing.** That covers self-exclusion, a break, signs of harm, a lock, an opt-out and a hold. If any tool that can reach the player gives no answer, the player counts as blocked (`core/protection.py`).
4. **The strictest rule wins.** Where a licence and a country differ, the stricter one applies. A missing or old rule becomes a question for a person (`core/rulebook.py`). Only one public licence, Anjouan's, is written down so far.
5. **Nobody is tipped off.** Only the MLRO team can read a suspicion. Everyone else sees that a player is on hold, in the same words whatever the reason.
6. **One store per operator.** Its entries can't be changed, and a missing one shows. Nothing is shared between operators.

## Exams

Every agent has an exam of planted faults and ordinary cases. It passes when it catches 95% of the faults, raises false alarms on no more than 5% of the ordinary cases, and misses none of the critical ones. The exams are small and were written together with the rules, so a pass shows that the rules work as designed. It doesn't show how an agent does on a real operator's data. That needs a trial on real cases a person has already decided.

## What the host must provide

- **Sign-in:** `Cases` and the MLRO desk take a function that turns the host's proof of sign-in into a person and their roles. Without one, nobody can decide.
- **The mark:** use `FileMark` with a file that whoever can change the database can't change.
- **A separate database for the MLRO desk**, which no other agent can open.
- **Facts:** each agent takes plain records. The code that reads them from an operator's platform isn't written yet. A wallet screening result comes in through `kyc.from_wallet_screening`.
