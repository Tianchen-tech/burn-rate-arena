# Burn Rate · private rules and development evidence

**Season 00** is a game prototype. The ten firms are fictional policies. The numbers are synthetic game parameters. Keep this file and the spectator log outside all CEO workspaces.

## Turn order and information

Every firm starts with $1 million in cash and a copy of the same 50,000 active legacy accounts. A month has 30 days. M01 starts with no historical transactions. M02 through M12 provide the prior close, the previous private memo, public press statements, sales ordering, active users, coarse cash health and twelve market prices. The engine collects all surviving firms' decisions before clearing any bids.

The engine stores USD cents and validates budgets before settlement. A firm has two action points each month. A unique country/platform/component repair costs $10,000 and one point, even if the diagnosis is wrong. The repair takes effect only on a previously active defect. A new deployment costs $20,000 and one point. Waiting and cutting are free. Campaigns cost the quoted amount. Cash commitments may use the entire opening balance. Payroll and platform fees are due at close.

The monthly packet has seven tables. Players includes a separate internal account. Logins records one active row per account-month with client version and a reset-hour marker. Payments records an initial attempt and at most one retry per checkout. Refunds links a full refund to its checkout. UA spend reports delivered quantities and billed prices. A/B assignments contains a separate preview panel. Ledger reconciles cash. Internal GM activity creates a $90,000 payment in M02 and contributes no external cash. The exhibition does not simulate daily player histories or a historical warm-up.

## Finite paid inventory

The same dollar competes for users only within a given country and channel. Let D be total bid cents, F the current floor CPI in cents and Q the current number of installs available. Each market draws a common floor multiplier in [0.87,1.12) and an inventory multiplier in [0.87,1.13). The baseline vectors use country order US, JP, DE, BR and channel order A, B, C.

| Market | A social | B search | C rewarded |
|---|---:|---:|---:|
| US | $11.60 / 9,600 | $14.20 / 6,900 | $6.50 / 11,100 |
| JP | $10.60 / 8,800 | $13.90 / 6,000 | $6.20 / 9,500 |
| DE | $8.60 / 7,600 | $11.60 / 5,400 | $5.20 / 9,100 |
| BR | $6.20 / 8,100 | $8.20 / 5,200 | $3.60 / 11,600 |

```
P = max(ceil(F * (1 + 0.48 * (D / (F * Q)) ** 1.65)), ceil(D / Q))
installs_i = floor(bid_i / P)
invoice_i = installs_i * P
```

The second term guarantees the inventory cap. The first adds price pressure and can leave inventory unsold. Each competitor pays the same market price. There is no priority based on execution order. The UI's bid-removal comparison sets one firm's budget to zero in the same month and recomputes P with the same floor, inventory and competing bids. It measures a mechanical price difference. Subsequent behavior and profit changes need a separate rerun.

## Cash, churn and enterprise value

Every month adds 2,400 organic registrations per firm. Organic players use the social channel's country economics. All current players have one monthly chance of starting a checkout. Base checkout probability is 7.8% times the country/channel value factor, quality, shipped product multipliers and any one-month promotion. Regular first attempts fail with probability 2%, half of failures recover, and 3% of successful transactions are refunded. The catalog is $9.99, $29.99, $79.99, $199.99 and $499.99 with probabilities 32%, 32%, 20%, 13% and 3%. This simplified economy omits the full SLG whale and FX models.

The monthly operating charge is $93,000 plus $0.32 per active account. Platform fees are 22% of gross less refunds. A/B/C base monthly carry probabilities are 66%, 77% and 41%, adjusted by quality, features and incidents. Carry is capped at 93%. Once lost, a player cannot return. Each month's carry is drawn after that month's operations.

```
cash_close = cash_open + genuine_gross - refunds - platform_fee
             - operations - ad_invoices - repair_costs - launch_costs - campaign_cost
value = cash_close + sum_over_active_players((r + r^2 + r^3) * net_monthly_margin)
                   - 3 * fixed_monthly_cost
```

The forecast starts from the closing month's active roster, before its next carry draw. It uses expected successful cash after fees and refunds, less the variable service charge. It holds current features and unresolved incidents fixed, with no future acquisitions, organic entrants, promotions, new defects or management interventions. It is an in-game run-off metric. A solvent firm can have negative value. Closing cash below zero removes the firm permanently. Survivors rank by value. Later bankruptcies rank ahead of earlier ones. Exact ties use the studio name for stable display order.

## Private story design

- The six separate preview experiments enroll 24,000 simulated panelists each, evenly split between platform and variant. The panel is a diagnostic sample outside production cash. M01, M03, M05, M07, M09 and M11 create tests. The next month's packet reveals early results. Waiting one more month reveals day-28 metrics. The latest pending item has priority. Treatments persist once shipped and apply to the chosen platforms.
- The daily reminder changes Android carry by +6 percentage points and iOS by −6 points. These are heterogeneous effects. The pooled signal can cancel. The preview and production endpoints are different, so a preview is evidence about direction, not a guaranteed cash forecast. Fast checkout is a null. The pass preview is delayed. In M12 there is no extra free future observation.
- JP Android legacy routing deteriorates in M03, BR iOS catalog access in M06, US Android client retention in M09 and DE iOS catalog access in M10. A faulty legacy route fails 58% of first attempts and recovers 20% of failures. Catalog incidents multiply checkout probability by 0.48, client incidents multiply carry by 0.48. These are game abstractions. No pop-up identifies them in the packet.
- In M07–M09, paid channel A entrants have a lasting 0.45 quality multiplier. The reset marker is more common among search entrants. It has no direct causal effect. The $150,000 Midnight rush campaign multiplies checkout probability by 1.00. Other pitches have different outcomes, including a costly weak sale and a potentially profitable guild event. The replay records paid costs separately from modeled incremental gains.
- Policies see aggregate past signals and available preview statistics. Their decision logic does not read latent player quality, future signals or active incident tags. Spending, deployment, offer selection and repair behavior differ by policy. Scripted press quotes may mention last month's top sales firm. The bots do not interpret free-text rhetoric. Public dialogue is spectator content until actual language-model agents participate.

## Balance check and interpretation

The tuning sweep used seeds 20261215–20261246. Across 32 base seasons, Orbit won 21, Cobalt 9 and Rook 2. Seven or eight firms survived, with the first exit in M10. Auto's median rank was sixth. Replacing Moss with a completely inactive CEO won 3/32, down from 29/32 in an earlier tuning pass. Setting only Orbit's M11–12 bids to zero increased closing cash in 32/32 and increased final value in 0/32. Median value change was about −$83,605. These are same-seed development checks. They do not demonstrate a universally dominant or optimal strategy. The game is hard on cash and the final month can still favor conserving cash on poor markets.

## Before a real AI season

Use fresh, undisclosed prize-season parameters and seeds. The exhibition is public rehearsal material. Start from the same fully specified task for each player. Provision each isolated turn with its own historical data and the bulletin. Relay the public quotes as untrusted data. A private memo is a short management handoff that the contestant elects to publish after the match. Do not request or expose hidden model reasoning.

The proposed tournament controller would limit each turn to ten read-only analytical requests, one 600-second clock and a 50-row response preview. It would record all decisions and product versions, save invalid results, classify infrastructure interruptions separately, and hold back other players' decisions until all have submitted. The current local desk is designed for a human operator. It does not enforce a secure multi-provider sandbox or Python query limits. The live controller, credentials, API spending and actual model tournament are outside this local build.

For a scored series, rotate seats, rerun fixed policies and include a zero-spend control. Report delivery rate, survival, value, profit, time and query counts alongside the ranking. Separate genuine same-state comparisons from anecdotes. A correctly targeted repair is observable. A dollar claim about what that repair saved requires a paired settlement with the repair removed.

## v1.1 upgrades & Season 01 (`seasons/s01_private.json`)

- **Pluggable scenarios (`scenarios.py`):** Season 00 stays unchanged as public exhibition material; Season 01 uses a separate private config with rotated incidents (`DE/Android/legacy` M03, `JP/iOS/catalog` M05, `US/iOS/client` M08, `BR/Android/catalog` M10), flipped Simpson's-paradox polarity (`Smart push`: iOS +6.5 pp, Android −6.5 pp), and rotated M06–M08 social-channel poisoning.
- **Analyzable campaign pitches:** Every offer now ships a LiveOps pitch blurb plus a pre-season `past_campaigns` table in `game.duckdb`, alongside the `logins.reset_hour` confounding trap (`Midnight golden hour`) and the M02 `$95,000` `role='gm'` fake-whale trap (`Whale VIP gala`).
- **Immediate client-defect observability:** `logins` includes `crashed BOOLEAN` (baseline 1.5%, spiking to 45% under an active client defect on `client_version='2.1'`, then `2.1.1` once repaired).
- **No-amnesia context & richer Chinese broadcast copy:** `task.md` documents all 9 DuckDB tables (including `company_actions`), passes `shipped_features`/`submitted_repairs`/`pending_trials`/`past_offers`, and raises `private_memo` to 800 chars and `public_statement` to 180 chars (Chinese for Season 01).
- **Season 01 32-seed balance (`demo/balance_s01.json`):** Orbit wins 19/32, Cobalt 13/32; pure idle (`empty()`) wins **0/32**; stopping M11–M12 ads improves value **0/32** (median −$116,703); 6–7 survivors, first exit M07, mean 2.97 distinct leaders, Auto median rank 6th.
- **Multi-model controller (`controller.py`, `gateway.py`, `providers.py`):** Enforces identical 10-query / 50-row read-only SQL access across OpenAI-compatible APIs (DeepSeek thinking mode + OpenRouter unified reasoning) and macOS `sandbox-exec` + `AllowlistProxy` subscription CLIs (via Unix-socket `SQLGateway`), with per-turn checkpoint/resume and post-game SQL audit logs inside `replay.html`.

