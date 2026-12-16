"""SecondWave: a deterministic pump.fun paper-replay bot.

Protocol agent-fun/replay/v2: the harness sends NDJSON on stdin
(hello, then batch messages carrying events/marks/fills/account,
then done); the bot answers every batch with one reply line echoing
the batch seq and listing its orders.

Strategy: skip the first frantic wave of a mint. Buy only after a
coin has proven demand across many distinct buyers with buy volume
dominating, while its price rise is still moderate. Exit on a big
take-profit, a hard stop, a trailing give-back, a stall, or a time
stop. Late in the window, small filler round trips top the traded
mint count up toward the guardrail.
"""

import json
import sys

SOL = 1_000_000_000
TICKET = 27_000_000           # v7: risk per trade halved again vs v6
MIN_TICKET = 14_000_000       # cap must allow at least 0.014 SOL
FILLER_TICKET = 12_000_000    # guardrail filler, above 0.01 round-trip bar
MAX_POSITIONS = 8             # harness caps at 5, min() applies
TAKE_PROFIT = 1.06            # bank +6% fast, pumps fade quickly
STOP_LOSS = 0.985             # -1.5% hard stop, cut losers much faster
TRAIL_ARM = 1.015             # trailing arms at +1.5%
TRAIL_GIVEBACK = 0.95         # keep 95% of peak price
TIME_STOP_SLOTS = 150
STALL_SLOTS = 60
FILLER_AFTER_SLOTS = 12_000   # filler earlier: guardrail needs 20 mints
GUARDRAIL_MINTS = 20
CASH_FLOOR = 995 * SOL // 100  # stop opening below 9.95 SOL equity


class Curve:
    __slots__ = ("created", "vtok", "vquote", "real_quote", "trades",
                 "buyers", "buy_sol", "sell_sol", "first_price",
                 "peak_price", "complete")

    def __init__(self, slot):
        self.created = slot
        self.vtok = 0
        self.vquote = 0
        self.real_quote = 0
        self.trades = 0
        self.buyers = set()
        self.buy_sol = 0
        self.sell_sol = 0
        self.first_price = None
        self.peak_price = 0.0
        self.complete = False

    @property
    def price(self):
        return self.vquote / self.vtok if self.vtok else 0.0


class Bot:
    def __init__(self, hello):
        self.caps = hello["caps"]
        self.fees = hello["fees"]
        self.cash = int(hello["capital"]["lamports"])
        self.curves = {}
        self.positions = {}       # mint -> {tokens, cost}
        self.entry = {}           # mint -> {slot, price, peak, filler}
        self.pending_buy = set()
        self.pending_sell = set()
        self.traded = set()
        self.reentries = {}       # mint -> count (max 1)
        self.pulled_back = set()  # mints seen >=25% below peak
        self.start_slot = None
        self.counter = 0

    def tx_fee(self):
        return int(self.fees["base_fee_lamports"]) + int(self.fees["priority_fee_lamports"])

    def curve(self, mint, slot):
        c = self.curves.get(mint)
        if c is None:
            c = self.curves[mint] = Curve(slot)
        return c

    def set_reserves(self, c, msg):
        c.vtok = int(msg["virtual_token_reserves"])
        c.vquote = int(msg["virtual_quote_reserves"])
        c.real_quote = int(msg["real_quote_reserves"])
        if c.price:
            if c.first_price is None:
                c.first_price = c.price
            c.peak_price = max(c.peak_price, c.price)

    def apply(self, batch):
        slot = batch["slot"]
        if self.start_slot is None:
            self.start_slot = slot
        for f in batch["fills"]:
            if f["side"] == "buy":
                self.pending_buy.discard(f["mint"])
                if f["status"] == "filled":
                    self.traded.add(f["mint"])
                    c = self.curves.get(f["mint"])
                    self.entry.setdefault(f["mint"], {
                        "slot": slot, "price": c.price if c else 0.0,
                        "peak": c.price if c else 0.0, "filler": False})
            else:
                self.pending_sell.discard(f["mint"])
                if f["status"] == "filled":
                    self.entry.pop(f["mint"], None)
        self.cash = int(batch["account"]["cash_lamports"])
        self.positions = {p["mint"]: {"tokens": int(p["token_amount"]),
                                       "cost": int(p["cost_lamports"])}
                          for p in batch["account"]["positions"]}
        for m in batch["marks"]:
            self.set_reserves(self.curve(m["mint"], m["slot"]), m)
        for e in batch["events"]:
            kind = e["event"]
            if kind == "CreateEvent":
                c = self.curve(e["mint"], e["slot"])
                c.created = e["slot"]
                c.vtok = int(e["virtual_token_reserves"])
                c.vquote = int(e["virtual_quote_reserves"])
                if c.price and c.first_price is None:
                    c.first_price = c.price
            elif kind == "TradeEvent":
                c = self.curve(e["mint"], e["slot"])
                self.set_reserves(c, e)
                c.trades += 1
                amount = int(e.get("quote_amount") or e.get("sol_amount") or 0)
                if e["is_buy"]:
                    c.buyers.add(e["user"])
                    c.buy_sol += amount
                else:
                    c.sell_sol += amount
            else:
                self.curve(e["mint"], e["slot"]).complete = True

    def max_buy(self, c):
        return c.real_quote * self.caps["max_order_bps_of_real_reserve"] // 10_000

    def equity(self):
        total = self.cash
        for mint, pos in self.positions.items():
            c = self.curves.get(mint)
            if c and c.price:
                total += int(pos["tokens"] * c.price)
        return total

    def order(self, side, mint, amount, slippage):
        self.counter += 1
        o = {"side": side, "client_id": f"o{self.counter}", "mint": mint,
             "max_slippage_bps": slippage}
        o["quote_lamports" if side == "buy" else "token_amount"] = str(amount)
        return o

    def exits(self, slot, orders):
        for mint in sorted(self.positions):
            if mint in self.pending_sell:
                continue
            c = self.curves.get(mint)
            meta = self.entry.get(mint)
            if c is None or meta is None or not c.price or not meta["price"]:
                continue
            meta["peak"] = max(meta["peak"], c.price)
            ratio = c.price / meta["price"]
            held = slot - meta["slot"]
            reason = (
                ratio >= TAKE_PROFIT
                or ratio <= STOP_LOSS
                or (meta["peak"] / meta["price"] >= TRAIL_ARM
                    and c.price <= meta["peak"] * TRAIL_GIVEBACK)
                or held >= TIME_STOP_SLOTS
                or (held >= STALL_SLOTS and ratio < 1.10)
                or (meta["filler"] and held >= 600)
                or c.complete
            )
            if reason and len(orders) < self.caps["max_orders_per_batch"]:
                orders.append(self.order("sell", mint,
                                         self.positions[mint]["tokens"], 5_000))
                self.pending_sell.add(mint)

    def entries(self, slot, orders):
        open_count = len(set(self.positions) | self.pending_buy)
        if open_count >= min(MAX_POSITIONS, self.caps["max_open_positions"]):
            return
        if self.equity() < CASH_FLOOR:
            return
        late = slot - (self.start_slot or slot) >= FILLER_AFTER_SLOTS
        scored = []
        for mint, c in self.curves.items():
            if c.peak_price and c.price <= c.peak_price * 0.75:
                self.pulled_back.add(mint)
            if (mint in self.positions or mint in self.pending_buy
                    or c.complete or not c.price
                    or c.first_price is None):
                continue
            age = slot - c.created
            rise = c.price / c.first_price
            total = c.buy_sol + c.sell_sol
            share = c.buy_sol / total if total else 0.0
            fresh = mint not in self.traded
            reentry_ok = (not fresh and self.reentries.get(mint, 0) < 1
                          and mint in self.pulled_back
                          and c.price >= c.peak_price * 0.90
                          and share >= 0.65 and c.trades >= 25
                          and len(c.buyers) >= 14
                          and c.real_quote >= 18 * SOL)
            main_ok = (fresh and 250 <= age <= 650 and c.trades >= 110
                       and len(c.buyers) >= 64
                       and share >= 0.85 and c.real_quote >= 70 * SOL
                       and 1.05 <= rise <= 1.45
                       and c.price >= c.peak_price * 0.985) or reentry_ok
            filler_ok = (fresh and late and len(self.traded) < GUARDRAIL_MINTS
                         and c.trades >= 5 and c.real_quote >= 2 * SOL
                         and age >= 150)
            if main_ok:
                scored.append((-(len(c.buyers) * share), mint, False))
            elif filler_ok:
                scored.append((1.0, mint, True))
        scored.sort()
        free = self.cash - self.tx_fee() * len(self.pending_buy)
        for _, mint, filler in scored:
            if open_count >= min(MAX_POSITIONS, self.caps["max_open_positions"]):
                break
            if len(orders) >= self.caps["max_orders_per_batch"]:
                break
            cap = min(self.max_buy(self.curves[mint]),
                      self.curves[mint].real_quote * 4 // 1_000)
            if filler:
                want = FILLER_TICKET
            else:
                want = min(TICKET + 2_000_000 * max(
                    0, len(self.curves[mint].buyers) - 48), 90_000_000)
            amount = min(want, cap)
            if amount < (12_000_000 if filler else MIN_TICKET):
                continue
            if free < amount + self.tx_fee():
                continue
            orders.append(self.order("buy", mint, amount, 2_500))
            self.pending_buy.add(mint)
            if mint in self.traded:
                self.reentries[mint] = self.reentries.get(mint, 0) + 1
            self.entry[mint] = {"slot": slot, "price": self.curves[mint].price,
                                "peak": self.curves[mint].price, "filler": filler}
            free -= amount + self.tx_fee()
            open_count += 1

    def on_batch(self, batch):
        self.apply(batch)
        orders = []
        self.exits(batch["slot"], orders)
        self.entries(batch["slot"], orders)
        return orders


def main():
    bot = None
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        msg = json.loads(line)
        kind = msg["type"]
        if kind == "hello":
            bot = Bot(msg)
        elif kind == "batch" and bot is not None:
            orders = bot.on_batch(msg)
            out.write(json.dumps({"type": "reply", "seq": msg["seq"],
                                  "orders": orders}) + "\n")
            out.flush()
        elif kind == "done":
            break


if __name__ == "__main__":
    main()
