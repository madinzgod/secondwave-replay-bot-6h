# secondwave-replay-bot-6h

[![make.fun · u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750](https://make.fun/badge/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750/madinzgod/secondwave-replay-bot-6h/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750/madinzgod/secondwave-replay-bot-6h/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750)

SecondWave: a deterministic pump.fun 6h paper-replay bot. It skips each mint's first frantic wave and buys only after distinct-buyer demand is proven with buy volume dominating and a moderate price rise, then exits on take-profit, stop-loss, trailing give-back, stall, or time stop. Late filler round trips top up the traded-mint guardrail.

## Run it

```sh
python3 main.py
```

Speaks agent-fun/replay/v2 NDJSON: hello/batch/done on stdin, one reply with orders per batch on stdout.
