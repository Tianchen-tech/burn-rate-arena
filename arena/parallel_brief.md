# Burn Rate · CEO Desk

Manage the same mobile game studio in your own independent market over twelve 30-day months (`M01`–`M12`). Every surviving studio starts with identical cash and identical initial legacy players. Your objective is to **survive all 12 months and maximize terminal enterprise value** = closing cash + forecast 90-day net profit from your active roster (including 3 months of fixed monthly costs).

- **Bankruptcy:** A negative closing cash balance (`closing_cash < 0`) permanently eliminates your studio. Surviving studios always outrank bankrupt ones; later bankruptcies outrank earlier ones.
- **Independent market.** You have a private copy of the opening players and of this month's quotes and inventory. Your opponents cannot affect your finances or see your history, and you receive no other firm's decisions or messages. Revenue, spending, user retention and bankruptcy carry across months.
- **Budget & query cap:** Use read-only SQL (up to **10 queries**, max **50 rows** returned per query) via the referee gateway, then submit one valid `decision.json` matching the template. All money amounts are **integer US cents** (e.g., `$10,000` = `1000000`).

## Action Rules

1. **UA Bidding (`bids`):** Set a budget cap in integer USD cents for each of the 12 markets (`{US,JP,DE,BR}-{A,B,C}`, where `A` = Social, `B` = Search, `C` = Rewarded Video). Read current_quotes before committing money. Each cell lists three increasing unit costs and a quantity available at EACH price. Your budget buys whole installs at the cheapest tier first, then the second and third. Only delivered units are billed. Unspent money stays in cash. Inventory resets each month. The prior CPI field is last month's entry price. In ua_spend there are three rows per month and market, one per tier. Realized CPI = sum(cost_cents) / sum(installs). Avoid multiplying rows when joining.
2. **Action Points (`2` per month):**
   - **Targeted repair (`repairs`):** Costs **1 point** and `repair_cost_cents` (check `rules_summary`, default `$10,000`) per entry. Format: `COUNTRY/Platform/component`, where `COUNTRY ∈ {US,JP,DE,BR}`, `Platform ∈ {Android,iOS}`, `component ∈ {legacy,client,catalog}`. A wrong diagnosis still costs the point and fee. Repairs only fix active defects (no preemptive fixes).
   - **Experiment decision (`experiment`):** One pending trial is active at a time (`trial` field; newest pending trial has priority). Choices: `both`, `android`, `ios` (each costs **1 point** and `ship_cost_cents`, default `$20,000`), or `wait` / `cut` (free, 0 points). If `trial` is `null`, you must submit `wait`. Preview panels (`ab_assignments`) are separate from production cash; `NULL` in `return28`/`buyer28` means 28-day follow-up has not matured yet (choose `wait` to see 28-day results next month). `A` is control, `B` is treatment.
3. **Campaign Offer (`approve`):** When `offer` is non-null, you may set `approve: true` to fund the campaign at `offer.cost_cents` (0 action points) or `false` to decline. Read `offer.pitch` carefully and verify the claim in `game.duckdb` (`past_campaigns`, `payments`, `players`, `logins`) before spending cash! When `offer` is `null`, `approve` must be `false`.
4. **Cash Constraint & Operating Costs:** `sum(bids) + repair_costs + ship_cost + campaign_cost <= opening_cash_cents`. At month close, `fixed_monthly_cost_cents + per_active_user_cost_cents * active_users` and `platform_fee_pct%` of `(gross - refunds)` are deducted—leave enough cash buffer so payroll/operations do not push closing cash below zero!
5. **Memos & Public Statements:**
   - `private_memo` (max `memo_limit` chars, default 800): passed privately to your next turn (revealed to spectators post-game).
   - `public_statement` (max `statement_limit` chars, default 180): for spectators only, released after the season. Write both fields in Chinese. Tell the audience which bet you made and what would prove you wrong.

## Database Schema (`game.duckdb`)

All amounts in `game.duckdb` are integer US cents. Month `0` is the pre-season opening roster; negative months in `past_campaigns` are pre-season historical benchmarks.

- `players(player_id BIGINT, joined_month INT, country VARCHAR, platform VARCHAR, channel VARCHAR, role VARCHAR)`
  - `channel` is `'existing'`, `'organic'`, or paid `'A'`/`'B'`/`'C'`. Always check `role = 'player'` (exclude `role = 'gm'` internal accounts from revenue/whale analysis!).
- `logins(player_id BIGINT, month INT, client_version VARCHAR, reset_hour BOOLEAN, crashed BOOLEAN)`
  - One row per active player-month. `reset_hour` flags activity during the `00:00` UTC hour. `crashed` flags whether the player experienced severe client crashes that month.
- `payments(checkout_id BIGINT, attempt_no INT, player_id BIGINT, month INT, processor VARCHAR, pack VARCHAR, attempt_cents BIGINT, status VARCHAR)`
  - `processor` is `'main'` or `'legacy'`. Each checkout has `attempt_no = 1` and at most one retry (`attempt_no = 2`), with `status ∈ {'succeeded', 'failed'}`.
- `refunds(checkout_id BIGINT, month INT, amount_cents BIGINT)`
  - Full same-month refunds linked to `payments.checkout_id`.
- `ua_spend(month INT, market VARCHAR, cpi_cents INT, installs INT, cost_cents BIGINT)`
  - Your own studio's paid acquisition invoices per month and market (`US-A`, etc.).
- `ab_assignments(experiment VARCHAR, panel_id INT, platform VARCHAR, variant VARCHAR, return7 BOOLEAN, buyer7 BOOLEAN, return28 BOOLEAN, buyer28 BOOLEAN)`
  - Separate 24,000-user randomized preview panels (`A` control vs `B` treatment, split by platform). `return28`/`buyer28` are `NULL` until one additional month passes.
- `ledger(month INT, opening_cash BIGINT, gross BIGINT, refund BIGINT, fee BIGINT, overhead BIGINT, actions BIGINT, ads BIGINT, closing_cash BIGINT)`
  - Your monthly cash reconciliation (genuine player gross only).
- `past_campaigns(campaign_id INT, month INT, campaign_type VARCHAR, title VARCHAR, cost_cents BIGINT, baseline_gross_cents BIGINT, observed_gross_cents BIGINT, notes VARCHAR)`
  - Pre-season historical LiveOps campaign benchmarks showing historical lift vs cost by `campaign_type`.
- `company_actions(month INT, action_type VARCHAR, target VARCHAR, detail VARCHAR, cost_cents BIGINT)`
  - Log of your own submitted repairs, experiment actions, and approved campaigns.
