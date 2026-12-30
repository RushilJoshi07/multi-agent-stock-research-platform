# Phase 2 · Step 4: Quotes, positions and paper orders from Alpaca

Plan step 5 of [the Phase 2 proposal](../../../plans/phase-2-data-sources-proposal.md), section 4. Builds on
[the shared base](step-01-shared-base.md).

## 1. What this does, and what it doesn't

Alpaca is a broker with a practice account ("paper account"): real prices, play money. This step adds:

| File | What it can do |
| --- | --- |
| `quotes.py` | Read the latest buying and selling price |
| `positions.py` | Read what the practice account owns |
| `orders.py` | Send one practice order |
| `order_status.py` | Ask how an order stands, and store the change |
| `connection.py` | Make sure it is the practice account |

**One order has been sent, by the user, by hand,** on 30 December 2026: buy 1 Oracle share at no more than $50. No program
calls `orders.py` yet, and it decides nothing: finished code hands it a finished order. Its tests use only made-up brokers.

## 2. The code, explained

### Only the practice account (`connection.py`)

```python
if settings.alpaca_paper != "true":
if settings.alpaca_trading_url != PAPER_URL:
```

Both comparisons are exact. An address such as `https://paper-api.alpaca.markets.evil.example` *begins* right
and is refused. So is `True` with a capital T: a setting that somebody typed carelessly shouldn't start a program
that trades.

### Quotes are stored before they are used (`quotes.py`)

A report may show only numbers that can be traced to a stored row. So a quote is written to the database first, and
what the caller gets is read back from there. It can't get one that isn't stored.

Free quotes come from one exchange, IEX, which handles a small part of all trades. Every row says "IEX". A price of
0 means that nobody was buying or selling, so it is stored as missing.

Strange quotes aren't hidden or corrected. They get a note: "old" if the exchange has opened since, "crossed" if
somebody seems to pay more than somebody else asks.

### "Owns nothing" is not "no answer" (`positions.py`)

Say Alpaca doesn't answer, and the program reads that as "owns nothing". It would then buy stocks it already has. So
only a clear, empty list from Alpaca counts as owning nothing. The caller also has to say how old an answer may be.

### The order that must not happen twice (`orders.py`)

The danger: we send "buy 10 Oracle", and the line goes dead. Did it arrive? If we send again and it had arrived,
we own 20.

Every order carries a number of our own, made from the decision it belongs to. The steps are fixed:

1. Store "intended".
2. **Ask first:** does Alpaca already have an order with this number? If yes, store its answer and stop.
3. Was there a try in the last 10 minutes? Then stop. It may still be on its way.
4. Store "sending", then send **once**.
5. Store the answer. If none comes, ask for the number. If that doesn't help, store "unknown" and say so.

Why store "sending" *before* sending? If the program dies in the middle, the row is the only trace that something may
have gone out. Stored afterwards, it would be missing exactly when it matters.

### How did the order end? (`order_status.py`)

```
make paper-order-status ORDER=fathom-...
```

Sending an order and learning how it ended are two different jobs. The first needs a client that can send. The second must
not have one. So the reading half is a module of its own: it asks for one order by our number, and adds a row if something
changed. Its client refuses to send anything, and the module doesn't know the one that can. `orders.py` builds on it, never the
other way round.

If Alpaca doesn't know the number, that is an answer: "Alpaca has no order with this number". Until 30 December the program
said "alpaca is unavailable" there. That was wrong, and it matters: "it isn't there" and "I couldn't ask" call for different
actions. A real failure is still called unavailable.

### No AI can reach it

A test reads every program file and follows its imports. If a file outside a short list can reach `orders`, even
through three others, the test fails. It also fails if other code opens its own web connection. This is Sacred Gate
3, "code acts".

## 3. Decisions and rejected alternatives

- **After a timeout: look, don't repeat.** Most programs simply try again. That is right for reading, and wrong for
  buying.
- **A wait of 10 minutes.** It is a guess, not a measurement. Waiting too long costs a trade. Not waiting can cost
  twice the money.
- **A strange order under our number is a conflict, even if it looks right.** It happens if a database is restored from
  a copy. A person should look at it.
- **Our own small client, not Alpaca's package.** We need a handful of addresses, and a package would add many more
  dependencies.

## 4. Concepts introduced

- **Paper trading.** Trading with play money at real prices.
- **Bid and ask.** The highest price somebody pays, and the lowest somebody accepts. The gap is a cost.
- **Idempotency key.** A number that lets both sides see that two messages mean the same order.
- **Advisory lock.** A "do not disturb" sign in the database: a second run of the same decision waits.

## 5. Verification

- The tests stop the program at every step, before and after each message, and check a made-up broker that accepts
  everything twice. Within the wait there was never more than one order.
- They also let an order arrive late, cut the database connection in the middle of a question, and start two runs at
  once.
- 69 rules were broken on purpose over three rounds. The tests missed one at first, and now catch them all.
- Two code reviews. The first found that a quick retry could send a second order while the first was still on its way.
  The second found a way around the fix, if the database restarts at the wrong moment.

**What this doesn't prove:**

- That a number stays refused **after** its order has ended. Alpaca refused a repeated number half a second after the first one.
  After the 10 minutes, the protection rests on that.
- How a real position looks, or a filled order. Nothing was ever filled, so those shapes come from the documentation.
- That a computer that sleeps for more than 10 minutes in the very instant between "sending" and sending is safe.

**What the first real order showed** (30 December 2026, sent by the user with `make first-paper-order`,
[step 6](step-06-fewer-gaps.md)):

| Question that was open | Answer |
| --- | --- |
| Does Alpaca refuse a number it knows? | Yes: HTTP 422, code 40010001, "client_order_id must be unique" |
| What does it say to a number it doesn't know? | HTTP 404, as the code expected |
| Can the code read a real order? | Yes: stored as intended, sending, pending_new, with Alpaca's own number |

## 6. Interview defense

**Why not let the AI place the order directly? It's only play money.** The habit is what counts. An AI can be talked into
things by a headline it reads. Code with fixed limits can't.

**Can you promise that an order never happens twice? (hard)** Within the wait, yes, as far as our own code goes. After it,
only together with the broker. No program can promise more over a line that can go dead. What it can do is ask before
repeating, and say "I don't know" instead of guessing.

## 7. What comes next

Real answers from all three sources for five companies, and the Phase 2 gate.
