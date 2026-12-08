"""Run this (or schedule it daily) to get alerts when a watchlist stock enters the buy zone."""
import buffett_watchlist as wl

status, hits, sent = wl.run_and_alert()
for s in status:
    if "error" in s:
        print(f"  ?  {s['symbol']}: {s['error']}")
    else:
        flag = "🟢 BUY ZONE" if s["in_zone"] else "   waiting "
        print(f"{flag}  {s['name'][:28]:28}  price {s['price']:>9,.1f}   buy-below {s['trigger']:>9,.1f}")
print(f"\nNew alerts: {len(hits)}" + (f" (sent via {', '.join(sent)})" if sent else ""))
