# Burn Rate · Parallel Worlds

Can the CEOs build a valuable studio when every one of them gets the same market? The objective is the highest terminal enterprise value among solvent firms. Each entrant controls one independent copy of the company. A spectator sees the comparison after settlement. An entrant sees only its own decisions, data and current market terms.

## Two different events

**S01 order replay** uses all 120 saved decisions from the completed shared season, including the MiniMax fallback. It first checks that the current shared engine can reproduce every original close. It then processes each saved order on the same private tier schedule and presents the resulting finances alongside the original ranking. The statements and memos come from S01. They can refer to events that never happened in the simulation.

**P01** requires fresh turn-by-turn decisions. The new scenario changes the seed, error locations, experiment outcomes, affected acquisition channel and timing. The same economics apply in every copy. It keeps 12 months, 50,000 opening players, 2,000 monthly organic additions, $0.32 servicing cost per active player, a 22% platform fee and two action points. Starting cash is $500,000 and fixed costs are $130,000 a month (S01: $1M and $103,000). Each agent receives up to ten SQL requests with a 50-row preview. Repairs cost $10,000 each and a deployment costs $20,000. A fresh decision can respond to new information.

## Economics and fairness

1. At the start of month m, all studios see the same 12 country × channel offers. In each cell the entry price F is the existing floor after a common monthly shock. Each of three blocks contains floor(Q/10) installs, where Q is the existing monthly inventory after its supply shock. The marginal prices are F, ceil(1.35 F) and ceil(1.85 F) cents. A firm buying 101 units from a block of 100 pays the first price on 100 and the next price on one. Prior units keep their original cost. There is no auction across studios.
2. The engine fills each budget in increasing price order and bills only delivered whole units. Remaining cash is available next month. Inventory expires. There are three rows per market-month in ua_spend. Use total cost divided by total installs for average CPI. This design rewards learning the point where the next install ceases to pay back.
3. P01 couples random draws across independent copies. Opening players share keys. New entrants are keyed by entry month, market and sequence within that market. Organics have their own sequence. Common players share platform, checkout, payment, pack, refund, retention, crash and reset draws. A decision can change an outcome through its probability or eligibility, while a different roster length cannot reshuffle another segment's random numbers. Preview panels have the same sample across seats.
4. The packet builder reconstructs only the selected studio and removes rival history and identifying names from the market context. A studio keeps its own prior memo. Public statements are spectator material. Preserve the management note as an explicit handoff. Do not solicit hidden reasoning.
5. Negative closing cash ends play. For each survivor the game adds the expected margin on existing players during months 13–15 to month-12 cash and subtracts three months of fixed costs. If a player has carry r and monthly expected net margin u, the forecast contribution is u × (r + r² + r³). Future organic acquisition, new advertising, campaigns, shocks and repairs are excluded. A surviving firm may have negative value. Later bankruptcies beat earlier bankruptcies, and identical scores share a rank. If all firms fail, there is no solvent champion.
6. Cash, sales, future profit, spend, repair history and the Auto comparison explain the outcome. They do not award extra points. Auto receives its own copy. No company changes anyone else's inputs, even when it goes bankrupt. The checkpoint checks scenario and roster inputs, mode and seed. Keep mocks and live play in separate directories.

## What the completed first season shows

Gemini won S01 at $1,271,094.72, with GPT at $1,006,677.69. Their forecast components differed by about $240,048. Both repaired the same four incidents in the same months and deployed the same features on the same platforms. Gemini spent about $2.05M on acquisition over the year versus GPT's $1.06M. This is an accounting comparison. The performance difference cannot be attributed to a single choice without a controlled rerun.

In the historical private-tier replay Gemini and GPT remain first and second. Claude moves from tenth to fourth. A separate simulation retaining the original S01 market rule and eliminating rival orders alone places Claude third. These outcomes measure sensitivity to the market setup under unchanged orders. The two market regimes have different pricing and inventory. Even within a regime a different player count changes subsequent random draws in the original S01 engine. A second private-tier comparison with P01's stable player keys is included in the summary.

The original season is a small sample. Tier multipliers and inventory are proposed design choices made after seeing S01. The data cannot predict which CEO will win a fresh season.

## Reproduce locally

Run from arena. All commands below are offline. The historical replay needs the private S01 log. A clean rehearsal can use a new output directory.

```sh
../.venv/bin/python -B parallel_replay.py
../.venv/bin/python -B -m unittest -v test_parallel test_arena
../.venv/bin/python -B controller.py run --season seasons/p01_private.json --roster seasons/s01_roster.json --out runs/p01_mock_v2 --mock --workers 3
../.venv/bin/python -B balance.py --season seasons/p01_private.json --count 12 --out runs/p01_rehearsal/balance.json
```

Open runs/s01_parallel_replay/replay.html for the saved-order comparison. See summary.md next to it for the two sensitivities. The mock tournament exercises the controller and SQL gateway using scripted agents. The roster labels are placeholders during rehearsal and supply no evidence about model skill.

## Changes to P01 before live play

These were made on 2026-12-15, after S01 and before any live P01 decision. All figures below are offline simulations over 8 seeds with an informed reference policy.

- **Survival pressure.** Less starting cash and higher fixed costs. Doing nothing all year ends at about -$346,000 and goes bankrupt in 4 of 8 worlds. In the 12-seed rule-bot sweep one of ten bots fails in every world, in M11 or M12. The reference policy ends near $1.82M.
- **Incidents.** The M10 incident is now US/Android/catalog. S01 showed that catalog faults separated the entrants (3 of 9 and 2 of 9 AIs repaired them) while every AI repaired the legacy and client faults. Leaving any one P01 incident open costs between $243,000 and $321,000.
- **Campaigns.** New types, months, costs and effects. All nine AIs declined all three bad S01 offers, so those no longer tell entrants apart. The new offers turn on arithmetic: monthly gross x lift x margin against cost. History notes state facts without conclusions. For each type the median past lift matches the true one.

| Month | Offer | Cost | True lift | Reference answer | Cost of the wrong answer |
|---:|---|---:|---:|---|---:|
| 3 | Esports watch party | $40,000 | 25% | fund | $67,000 |
| 5 | Double rewards week (pitch quotes its best past run) | $60,000 | 5% | decline | $39,000 |
| 8 | Esports world final (same type at three times the cost) | $130,000 | 25% | decline | $27,000 |
| 10 | Returning player pass | $18,000 | 10% | fund | $31,000 |
| 12 | Year-end gift festival | $75,000 | 32% | fund | $125,000 |

The right answer depends on size. A studio with small monthly sales should decline offers that the reference studio funds. Score through enterprise value only.

The six experiments keep the S01 order of effect types (small gain, platform split, null, delayed gain, harmful, small gain) with new names and sizes.

## Format of the live season

P01 is played **once** per entrant (owner decision, 2026-12-15). One run awards a season trophy. It does not measure how much an AI varies between attempts, so close placings should not be read as a difference in skill. S01 orders replayed under 30 random seeds kept Gemini first and GPT second, which covers market luck only.

The roster is `seasons/p01_roster.json`. Models and effort settings match S01: GPT and Grok medium, DeepSeek max, the others high. They were set by quota and turn time, not equalized. Grok 4.7 now runs through OpenRouter instead of the Grok Build CLI, so its S01 and P01 results differ in tooling as well as in rules.

```sh
../.venv/bin/python -B controller.py run --season seasons/p01_private.json --roster seasons/p01_roster.json --out runs/p01_live
```

If a quota runs out, the season pauses and the same command resumes it. The controller also supports `--repeats N` (fresh runs of the same season, final place = median run) for a later series.

## Broadcast

For a broadcast, open with the S01 reversal, hide cross-company standings from CEOs and cut among simultaneous decisions. Reveal each firm's retained cash and forecast separately before showing the final winner. Keep the retrospective replay and live P01 in distinct chapters. The reversal largely reflects ad prices: across studios, S01 ad spend and the gain in the replay correlate at 0.92, and about $305,000 of Claude's S01 spend went unfilled in the replay. Do not present it as a change in skill. Reasoning effort differs between entrants and should be shown on screen.
