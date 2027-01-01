# Specialist agents for gambling operators

Agents for online casinos, sportsbooks and prediction markets. They live in [`specialists/`](../specialists) and share one core. An operator chooses the agents it wants; its licences and its players' countries choose the rules.

**Where this stands:** each agent is a set of fixed rules, tested on made-up cases. None is connected to a live platform, none uses a model yet, and none has a screen. The default limits are placeholders for each operator to set. This is not legal advice.

### Casinos and sportsbooks

| Agent | What it does | Who decides | Try it |
|---|---|---|---|
| KYC and AML | Says whether a deposit or withdrawal is clear, held or escalated | KYC reviewer | `python -m specialists.kyc` |
| MLRO support | Keeps a restricted case for each suspicion, with the deadline, the gaps and a draft report | MLRO | `python -m specialists.mlro` |
| Fraud and bonus abuse | Ties accounts to one person, and finds repeated bonuses, opposite bets and money that passes straight through | Risk lead | `python -m specialists.fraud` |
| Responsible gambling | Flags signs of harm to a trained person, and blocks every offer until that person clears the player | Player protection | `python -m specialists.harm` |
| Compliance reporting | Keeps the reporting calendar for several licences and brands, and checks each return | Compliance officer | `python -m specialists.compliance` |
| Blocked-country guard | Says whether someone may sign up, pay or play from where they are, and finds who got through | Compliance officer | `python -m specialists.geo_guard` |
| Law watch | Lists what a new law touches and what to do by when, with an exit list for a ban | Compliance officer | `python -m specialists.law_watch` |
| Payments | Matches the platform's record of each payment with the provider's | Payments lead | `python -m specialists.payments` |
| Chargebacks and disputes | Says which disputes to contest, and drafts the answer from evidence on file | Payments lead | `python -m specialists.chargebacks` |
| VIP management | Lists who needs a reply, whose withdrawal is stuck and who is going quiet | VIP lead | `python -m specialists.vip` |
| Player retention | Picks who may get an offer, and keeps some players back to measure the effect | Marketing lead | `python -m specialists.retention` |
| Bonuses and promotions | Checks an offer's terms and cost before launch, and each claim | Marketing lead | `python -m specialists.bonuses` |
| Affiliates | Checks traffic, promotions and commission invoices | Affiliate lead | `python -m specialists.affiliates` |
| Customer support | Sorts messages, puts danger first and drafts simple answers | Support team | `python -m specialists.support` |
| Complaints | Tracks deadlines, drafts answers and counts repeated subjects | Complaints lead | `python -m specialists.complaints` |
| Data protection | Works out what to send, delete or keep when a player asks | Data protection officer | `python -m specialists.privacy` |
| Market entry, partner due diligence, audit readiness | Three agents that list what is missing, old or a red flag | Compliance officer | `python -m specialists.checklists` |
| Game providers | Checks rounds, certified payback, versions and bills | Games lead | `python -m specialists.games` |
| Finance reporting | Works out revenue by brand, and whether players' balances add up | Finance lead | `python -m specialists.finance` |

### Prediction markets

Integrity, results and settlement also work for a sportsbook. These agents share one record of each market, its rules and its results. Pricing and integrity share nothing, so that whoever polices a market has no interest in its price.

| Agent | What it does | Who decides | Try it |
|---|---|---|---|
| Market creation | Turns a story, already broken into parts, into a question with exact rules, and drops banned topics | Markets lead | `python -m specialists.market_creation` |
| Market rules checker | Finds what a market's rules don't cover, before it opens | Markets lead | `python -m specialists.market_rules` |
| Pricing and liquidity | Watches gaps, depth and our own risk, and suggests prices | Trading lead | `python -m specialists.pricing` |
| Market integrity | Finds insider trading, wash trading, well-timed long shots and coordinated bets | Integrity lead | `python -m specialists.integrity` |
| Results | Compares independent sources and keeps the proof | Settlement lead | `python -m specialists.results` |
| Settlement | Proposes a result when the market's named sources agree, and checks payouts | Settlement lead | `python -m specialists.settlement` |
| Settlement disputes | Drafts a ruling for a person who had no part in the settlement | Dispute lead | `python -m specialists.market_disputes` |

## Rules that hold for every agent

1. **An agent proposes and a person decides.** No agent can send a message, move money, change an account, settle a market or file a report. A signed-in person with the right role decides once, before the proposal expires, and an approval is checked against fresh facts. A proposal can also bar people who took part in what is being decided (`core/cases.py`).
2. **Fixed rules decide, never a model.** A model may later help with wording. It won't choose an outcome.
3. **A blocked player gets no marketing.** That covers self-exclusion, a break, signs of harm, a lock, an opt-out and a hold. If any tool that can reach the player gives no answer, the player counts as blocked (`core/protection.py`). Every offer goes through one gate (`core/offers.py`).
4. **The strictest rule wins.** Where a licence and a country differ, the stricter one applies. A missing or old rule becomes a question for a person (`core/rulebook.py`). Only one public licence, Anjouan's, is written down so far.
5. **Nobody is tipped off.** Only the MLRO team can read a suspicion. Everyone else sees that a player is on hold, in the same words whatever the reason.
6. **One store per operator.** Its entries can't be changed, and a missing one shows. Nothing is shared between operators.

## Exams

Every agent has an exam of planted faults and ordinary cases. It passes when it catches 95% of the faults, raises false alarms on no more than 5% of the ordinary cases, and misses none of the critical ones. The exams are small and were written together with the rules, so a pass shows that the rules work as designed. It doesn't show how an agent does on a real operator's data. That needs a trial on real cases a person has already decided.

## Known limits

- Support reads English only, by fixed word lists. Anything it doesn't recognise goes to a person, but a cry for help in other words could be missed, so a person must still read every message.
- Market creation can't read raw news, and its banned topics are English word lists. A person must check each draft for topics the words miss.
- The market rules checker finds subjects that are missing from the text. It can't tell whether the wording is sound.
- Law watch reads notices that a person or a feed has written down. It doesn't search for them.
- The checklists, reporting duties and limits are starting points. The operator's own lawyers and auditors must complete them.
- The game payback check assumes stakes of similar size.

## What the host must provide

- **Sign-in:** `Cases` and the MLRO desk take a function that turns the host's proof of sign-in into a person and their roles. Without one, nobody can decide.
- **The mark:** use `FileMark` with a file that whoever can change the database can't change.
- **A separate database for the MLRO desk**, which no other agent can open.
- **Facts:** each agent takes plain records. The code that reads them from an operator's platform isn't written yet. A wallet screening result comes in through `kyc.from_wallet_screening`.
