import { Fragment, useEffect, useRef, useState } from "react";
import { api, tg, usePoll } from "./api.js";
import { Account, Gate, Setup } from "./Account.jsx";
import { Wallets } from "./Wallets.jsx";

const num = (v, d = 2) => v.toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d });
const sign = (v) => (v > 0 ? "+" : v < 0 ? "−" : "");
const money = (v) => {
  const d = v !== 0 && Math.abs(v) < 0.1 ? 3 : 2;
  return `${sign(Number(v.toFixed(d)))}${num(Math.abs(v), d)}`;
};
const pct = (v, d = 1) => (v == null ? "–" : `${num(v * 100, d)}%`);
const spct = (v, d = 2) => (v == null ? "–" : `${sign(Number((v * 100).toFixed(d)))}${num(Math.abs(v * 100), d)}%`);
const tone = (v) => (Math.abs(v) < 0.0005 ? "" : v > 0 ? "up" : "down");
const px = (v) => (v >= 1 || !v ? num(v) : v.toLocaleString("en-US", { maximumSignificantDigits: 4 }));
const coin = (s) => s.replace(/USDT$/, "");
const when = (t) =>
  new Date(t * 1000).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
const month = (t) => new Date(t * 1000).toLocaleDateString("en-GB", { month: "short", year: "numeric" });
const toman = (v) => Math.round(v).toLocaleString("en-US");

function moneyView(unit, rate) {
  const tmn = unit === "TMN" && rate > 0;
  const scale = tmn ? rate : 1;
  const unitName = tmn ? "TMN" : "USDT";
  return {
    unit: unitName,
    rate: tmn ? rate : 0,
    plain: (v) => (tmn ? toman(v * scale) : num(v)),
    signed: (v) => {
      const x = v * scale;
      if (!tmn) return money(v);
      const d = Math.round(x);
      return `${sign(d)}${toman(Math.abs(d))}`;
    },
  };
}

function QuoteToggle({ unit, setUnit, rate }) {
  if (!(rate > 0)) return null;
  return (
    <div className="quote">
      <div className="seg" role="group" aria-label="Display currency">
        {["USDT", "TMN"].map((u) => (
          <button key={u} type="button" className={unit === u ? "on" : ""} aria-pressed={unit === u}
            onClick={() => setUnit(u)}>{u}</button>
        ))}
      </div>
      <small>1 USDT = {toman(rate)} TMN</small>
    </div>
  );
}

const TABS = [
  ["home", "Overview", "M3 13h8V3H3zm10 8h8V11h-8zM3 21h8v-6H3zm10-18v6h8V3z"],
  ["positions", "Positions", "M4 19V9m6 10V5m6 14v-7m4 7H2"],
  ["history", "History", "M12 7v5l3 2M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0z"],
  ["strategy", "Strategy", "M3 17l6-6 4 4 8-8m0 0h-5m5 0v5"],
  ["controls", "Controls", "M4 7h10m4 0h2M4 17h4m4 0h8M16 5v4M10 15v4"],
  ["wallets", "Wallets", "M4 7h16v10H4zm0 0l3-3h10l3 3"],
  ["account", "Account", "M16 8a4 4 0 1 1-8 0 4 4 0 0 1 8 0zM4 21a8 8 0 0 1 16 0"],
];

export default function App() {
  const session = usePoll("/me", 15000);
  const { data: me, error, set: setMe, reload } = session;
  if (error?.status === 401) return <Center title="Access denied" text={error.message} />;
  if (!me) return error ? <Center title="Can't reach the bot" text={error.message} /> : <Center text="Loading…" />;
  if (me.access !== "approved") return <Gate me={me} setMe={setMe} reload={reload} />;
  if (!me.running) return <Setup me={me} setMe={setMe} reload={reload} />;
  return <Dashboard key={me.mode} me={me} setMe={setMe} reload={reload} />;
}

const SCOPED = ["positions", "history", "strategy", "controls"];

function Dashboard({ me, setMe, reload }) {
  const [tab, setTab] = useState("home");
  const [toast, setToast] = useState(null);
  const [picked, setPicked] = useState(null);
  const [unit, setUnit] = useState(() => {
    try { return localStorage.getItem("quote") === "TMN" ? "TMN" : "USDT"; } catch { return "USDT"; }
  });
  const chooseUnit = (next) => {
    setUnit(next);
    try { localStorage.setItem("quote", next); } catch { /* private mode */ }
  };
  const all = usePoll("/overview");
  const o = all.data;
  const wallets = o?.wallets || me.wallets || [];
  const wallet = wallets.some((w) => w.id === picked) ? picked : wallets[0]?.id;
  const q = wallet ? `wallet=${wallet}` : "";
  const summary = usePoll(`/summary?${q}`);
  // Ignore data left over from the previously selected wallet.
  const s = summary.data && (summary.data.wallet ?? wallet) === wallet ? summary.data : null;
  const scoped = SCOPED.includes(tab);
  const head = scoped && s ? s : o;

  useEffect(() => {
    if (!toast) return;
    const id = setTimeout(() => setToast(null), 5000);
    return () => clearTimeout(id);
  }, [toast]);

  const gone = [403, 412].includes(all.error?.status);
  useEffect(() => {
    if (gone) reload();
  }, [gone, reload]);

  const go = (id) => { setTab(id); window.scrollTo(0, 0); };
  const changed = (next) => { setMe(next); all.reload(); summary.reload(); };

  if (all.error?.status === 401) return <Center title="Access denied" text={all.error.message} />;
  if (!o) return all.error ? <Center title="Can't reach the bot" text={all.error.message} /> : <Center text="Loading…" />;
  const many = o.wallets.length > 1;

  return (
    <div className="app">
      <header>
        <span className={`badge ${o.mode}`}>{o.mode === "live" ? "Live" : "Paper"}</span>
        {scoped && many && (
          <select className="wallet-pick" aria-label="Trading wallet" value={wallet || ""}
            onChange={(e) => setPicked(Number(e.target.value))}>
            {wallets.map((w) => <option key={w.id} value={w.id}>{w.name}</option>)}
          </select>
        )}
        {head === o && many && o.running < o.wallets.length
          ? <span className={`status plain ${o.status}`}>{o.running} of {o.wallets.length} running</span>
          : <span className={`status ${head.status}`}>{head.status}</span>}
      </header>
      {(all.error || (scoped && summary.error)) && <div className="banner warn">Connection lost. Showing the last known data.</div>}
      {(scoped ? (s ? [s] : []) : o.wallets).map((w) => <Alerts key={w.id ?? wallet} s={w} name={!scoped && many ? w.name : ""} />)}
      {me.pending > 0 && tab !== "account" && (
        <button className="banner info" onClick={() => setTab("account")}>
          {me.pending === 1 ? "1 person is" : `${me.pending} people are`} waiting for access. Review
        </button>
      )}
      <main>
        {tab === "home" && <Home s={o} unit={unit} setUnit={chooseUnit} onOpen={(id) => { setPicked(id); go("positions"); }} />}
        {scoped && !s && <Loading q={summary} />}
        {scoped && s && (
          <Fragment key={wallet}>
            {tab === "positions" && <Positions wallet={q} />}
            {tab === "history" && <History s={s} wallet={q} />}
            {tab === "strategy" && <Strategy wallet={q} />}
            {tab === "controls" && <Controls s={s} wallet={q} many={many}
              refresh={() => Promise.all([summary.reload(), all.reload()])} notify={setToast} />}
          </Fragment>
        )}
        {tab === "wallets" && <Wallets me={me} setMe={changed} notify={setToast} unit={unit} setUnit={chooseUnit} rate={o.usdt_tmn} />}
        {tab === "account" && <Account me={me} setMe={changed} reload={reload} notify={setToast} />}
      </main>
      {toast && (
        <div className={`toast ${toast.bad ? "bad" : ""}`} role="status" onClick={() => setToast(null)}>
          {toast.text}
        </div>
      )}
      <nav>
        {TABS.map(([id, label, d]) => (
          <button key={id} className={tab === id ? "on" : ""} aria-current={tab === id ? "page" : undefined}
            onClick={() => go(id)}>
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d={d} /></svg>
            {label}
            {id === "account" && me.pending > 0 && <i className="count">{me.pending}</i>}
          </button>
        ))}
      </nav>
    </div>
  );
}

function Alerts({ s, name }) {
  const pre = name ? `${name}: ` : "";
  return (
    <>
      {!s.healthy && <div className="banner warn">{pre}{s.error ? `Engine problem: ${s.error}` : "Waiting for market data…"}</div>}
      {s.status !== "running" && (s.status_reason || name) && (
        <div className={`banner ${s.status === "halted" ? "bad" : "warn"}`}>
          {pre}{s.status_reason || s.status}
        </div>
      )}
      {s.buys_blocked && <div className="banner warn">{pre}Daily loss limit reached. Buying resumes tomorrow (UTC).</div>}
    </>
  );
}

const Center = ({ title, text }) => (
  <div className="center">{title && <h2>{title}</h2>}<p>{text}</p></div>
);
const Stat = ({ label, value, cls = "" }) => (
  <div className="stat"><span>{label}</span><b className={cls}>{value}</b></div>
);
const Loading = ({ q }) => <p className="muted pad">{q.error ? q.error.message : "Loading…"}</p>;

function Chart({ points, label, format = num }) {
  const [hover, setHover] = useState(null);
  if (points.length < 2) return <p className="muted chart-empty">The chart fills in as the bot runs.</p>;
  const W = 340, H = 140;
  const xs = points.map((p) => p[0]), ys = points.map((p) => p[1]);
  const x0 = xs[0], x1 = xs[xs.length - 1];
  let lo = Math.min(...ys), hi = Math.max(...ys);
  const padY = Math.max((hi - lo) * 0.1, hi * 0.002);
  lo -= padY; hi += padY;
  const X = (x) => ((x - x0) / (x1 - x0 || 1)) * W;
  const Y = (y) => H - ((y - lo) / (hi - lo)) * H;
  const line = points.map((p, i) => `${i ? "L" : "M"}${X(p[0]).toFixed(1)},${Y(p[1]).toFixed(1)}`).join("");
  const color = tone(ys[ys.length - 1] - ys[0]) === "down" ? "var(--down)" : "var(--up)";
  const move = (e) => {
    const r = e.currentTarget.getBoundingClientRect();
    const t = x0 + ((e.clientX - r.left) / r.width) * (x1 - x0);
    let best = 0;
    points.forEach((p, i) => { if (Math.abs(p[0] - t) < Math.abs(points[best][0] - t)) best = i; });
    setHover(best);
  };
  const h = hover != null && points[hover];
  return (
    <div className="chart">
      <div className="chart-tip">{h ? `${format(h[1])} · ${label(h[0])}` : "\u00a0"}</div>
      <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" role="img" aria-label="Equity chart"
        onPointerMove={move} onPointerDown={move} onPointerLeave={() => setHover(null)}>
        <path d={`${line}L${W},${H}L0,${H}Z`} fill={color} opacity="0.12" />
        <path d={line} fill="none" stroke={color} strokeWidth="2" vectorEffect="non-scaling-stroke" />
        {h && <line x1={X(h[0])} x2={X(h[0])} y1="0" y2={H} stroke="var(--muted)" vectorEffect="non-scaling-stroke" />}
      </svg>
      <div className="axis"><span>{label(x0)}</span><span>{label(x1)}</span></div>
    </div>
  );
}

function Home({ s, unit, setUnit, onOpen }) {
  const [range, setRange] = useState("7d");
  const eq = usePoll(`/overview/equity?range=${range}`, 30000);
  const many = s.wallets.length > 1;
  const fx = moneyView(unit, s.usdt_tmn);
  const seen = useRef(s.budget);
  useEffect(() => {
    if (seen.current !== s.budget) { seen.current = s.budget; eq.reload(); }
  }, [s.budget]);
  const points = eq.data && (fx.rate ? eq.data.points.map(([t, v]) => [t, v * fx.rate]) : eq.data.points);
  return (
    <>
      <section className="card hero">
        <QuoteToggle unit={unit} setUnit={setUnit} rate={s.usdt_tmn} />
        <span className="muted">{many ? `Total equity, ${s.wallets.length} wallets (${fx.unit})` : `Equity (${fx.unit})`}</span>
        <div className={`big ${fx.rate ? "tmn" : ""}`}>{fx.plain(s.equity)}</div>
        <div className={tone(s.pnl)}>{fx.signed(s.pnl)} ({spct(s.pnl_pct)}) all time</div>
        {points ? <Chart points={points} label={when} format={(v) => `${fx.plain(fx.rate ? v / fx.rate : v)} ${fx.unit}`} /> : <Loading q={eq} />}
        <div className="seg">
          {["1d", "7d", "30d", "all"].map((r) => (
            <button key={r} className={r === range ? "on" : ""} onClick={() => setRange(r)}>{r}</button>
          ))}
        </div>
      </section>
      <section className="grid">
        <Stat label="Today" value={<>{fx.signed(s.day_pnl)} <span className={`sub ${tone(s.day_pnl)}`}>{spct(s.day_pnl_pct)}</span></>} cls={tone(s.day_pnl)} />
        <Stat label="Invested" value={`${fx.plain(s.invested)} · ${pct(s.equity ? s.invested / s.equity : 0, 0)}`} />
        <Stat label="Cash" value={fx.plain(s.cash)} />
        <Stat label="From peak" value={s.drawdown > 0.0005 ? `−${pct(s.drawdown)}` : "0.0%"} />
      </section>
      {many && (
        <>
          <h3>Breakdown by wallet</h3>
          <section className="card list">
            {s.wallets.map((w) => (
              <button className="row wallet-row" key={w.id} onClick={() => onOpen(w.id)}>
                <span className="between">
                  <span className="grow"><b>{w.name}</b><small>{w.title}{w.status !== "running" && ` · ${w.status}`}</small></span>
                  <span className="right"><b>{fx.plain(w.equity)} {fx.unit}</b><small className={tone(w.pnl)}>{fx.signed(w.pnl)} ({spct(w.pnl_pct)})</small></span>
                </span>
                <span className="share" aria-hidden="true"><i style={{ width: `${s.equity ? (w.equity / s.equity) * 100 : 0}%` }} /></span>
                <span className="facts">
                  <span><small>Today</small><span className={tone(w.day_pnl)}>{fx.signed(w.day_pnl)}</span></span>
                  <span><small>Allocated</small>{fx.plain(w.budget)}</span>
                  <span><small>Invested</small>{pct(w.equity ? w.invested / w.equity : 0, 0)}</span>
                  <span><small>Positions</small>{w.positions}</span>
                </span>
              </button>
            ))}
          </section>
          <small className="hint">Tap a wallet to see its positions.</small>
        </>
      )}
      <h3>Recent activity</h3>
      <section className="card list">
        {s.events.length === 0 && <p className="muted">Nothing yet.</p>}
        {s.events.map((e) => (
          <div key={e.id} className="row event">
            <i className={`dot ${e.level}`} />
            <div><div>{e.message}</div><small>{e.wallet && `${e.wallet} · `}{when(e.ts)}</small></div>
          </div>
        ))}
      </section>
    </>
  );
}

function Positions({ wallet }) {
  const q = usePoll(`/positions?${wallet}`);
  if (!q.data) return <Loading q={q} />;
  const { positions, orders } = q.data;
  return (
    <>
      <h3>Open positions</h3>
      {positions.length === 0 && <div className="card muted">No open positions. Everything is in USDT.</div>}
      {positions.map((p) => (
        <section className="card" key={p.symbol}>
          <div className="between">
            <div><b className="title">{coin(p.symbol)}</b><small>{+p.qty.toFixed(6)} {coin(p.symbol)}</small></div>
            <div className="right"><b>{num(p.value)} USDT</b><small className={tone(p.pnl)}>{money(p.pnl)} ({spct(p.pnl_pct)})</small></div>
          </div>
          <dl>
            <dt>Entry</dt><dd>{px(p.entry)}</dd>
            <dt>Price</dt><dd>{px(p.price)}</dd>
            <dt>Share of equity</dt><dd>{pct(p.weight)}{p.target != null && ` (target ${pct(p.target)})`}</dd>
            <dt>Stop-loss</dt><dd>{p.stop ? px(p.stop) : "–"}</dd>
            <dt>Stop held by</dt><dd>{p.stop_on_exchange ? "Exchange order" : "Bot"}</dd>
          </dl>
        </section>
      ))}
      <h3>Open orders</h3>
      <section className="card list">
        {orders.length === 0 && <p className="muted">No open orders.</p>}
        {orders.map((o) => (
          <div className="row between" key={o.client_id}>
            <div><b>{o.side === "BUY" ? "Buy" : "Sell"} {coin(o.symbol)}</b><small>{o.type.replace("_", " ").toLowerCase()} · {+o.qty.toFixed(6)}</small></div>
            <div className="right">{px(o.stop_price || o.price)}<small>{o.stop_price ? "trigger" : "limit"}</small></div>
          </div>
        ))}
      </section>
    </>
  );
}

function History({ s, wallet }) {
  const [items, setItems] = useState([]);
  const [total, setTotal] = useState(null);
  const [error, setError] = useState("");
  const load = (offset) =>
    api(`/trades?limit=30&offset=${offset}&${wallet}`).then((d) => {
      setItems((old) => (offset ? [...old, ...d.trades] : d.trades));
      setTotal(d.total);
      setError("");
    }).catch((e) => setError(e.message));
  useEffect(() => { load(0); }, [s.trades, wallet]);
  return (
    <>
      <section className="grid three">
        <Stat label="Trades" value={s.trades} />
        <Stat label="Realized" value={money(s.realized)} cls={tone(s.realized)} />
        <Stat label="Fees" value={num(s.fees, s.fees < 0.1 ? 3 : 2)} />
      </section>
      {error && <div className="banner warn">{error}</div>}
      {total === null && !error && <p className="muted pad">Loading…</p>}
      {total === 0 && <div className="card muted">No trades yet.</div>}
      {items.length > 0 && (
        <section className="card list">
          {items.map((t) => (
            <div className="row" key={t.id}>
              <div className="between">
                <b><span className={t.side === "BUY" ? "up" : "down"}>{t.side === "BUY" ? "Buy" : "Sell"}</span> {coin(t.symbol)}</b>
                <b>{num(t.value)} USDT</b>
              </div>
              <div className="between">
                <small>at {px(t.price)} · fee {num(t.fee, 3)}</small>
                {t.pnl != null && <small className={tone(t.pnl)}>{money(t.pnl)}</small>}
              </div>
              <small>{t.reason}</small>
              <small>{when(t.ts)}</small>
            </div>
          ))}
        </section>
      )}
      {total > items.length && <button className="btn" onClick={() => load(items.length)}>Show more</button>}
    </>
  );
}

function Strategy({ wallet }) {
  const q = usePoll(`/strategy?${wallet}`, 30000);
  if (!q.data) return <Loading q={q} />;
  const { title, description, signals, backtest: bt, live, others, mode } = q.data;
  const m = bt?.metrics;
  const rows = bt ? [
    ["Return", spct(m.total_return, 1), spct(live.total_return)],
    ["Per year", spct(m.cagr, 1), "–"],
    ["Sharpe ratio", num(m.sharpe), live.sharpe == null ? "–" : num(live.sharpe)],
    ["Worst drop", pct(m.max_drawdown), pct(live.max_drawdown)],
    ["Avg invested", pct(bt.exposure, 0), pct(live.exposure, 0)],
    ["Sales", m.trades, live.trades],
    ["Winning sales", pct(m.win_rate, 0), pct(live.win_rate, 0)],
  ] : [];
  return (
    <>
      <section className="card">
        <b className="title">{title}</b>
        <p className="muted">{description}</p>
        {!signals && <p className="muted">Signals appear after the first daily check.</p>}
        {signals && !Object.values(signals.items).some((g) => g.weight > 0 || g.trends) && (
          <p className="muted">No coin qualifies right now, so this wallet stays in USDT.</p>
        )}
        {signals && Object.entries(signals.items).filter(([, g]) => g.weight > 0 || g.trends).map(([sym, g]) => (
          <div className="signal" key={sym}>
            <div className="between"><b>{coin(sym)}</b><span>Target {pct(g.weight)}</span></div>
            {g.trends && <div className="trends">
              {Object.entries(g.trends).map(([d, up]) => (
                <span key={d} className={up ? "on" : ""} aria-label={`${d} day trend ${up ? "up" : "down"}`}>{up ? "↑" : "↓"} {d}d</span>
              ))}
            </div>}
            {!g.trends && g.reason && <small>{g.reason}</small>}
          </div>
        ))}
      </section>
      {bt ? (
        <>
          <h3>Backtest and {mode === "live" ? "live" : "paper"} results</h3>
          <section className="card">
            <table>
              <thead><tr><th></th><th>Backtest<small>{month(bt.start)} – {month(bt.end)}</small></th>
                <th>{mode === "live" ? "Live" : "Paper"}<small>{live.days < 1 ? "under 1 day" : `${Math.floor(live.days)} days`}</small></th></tr></thead>
              <tbody>{rows.map(([k, a, b]) => <tr key={k}><td>{k}</td><td>{a}</td><td>{b}</td></tr>)}</tbody>
            </table>
            {live.sharpe == null && <small>The {mode} Sharpe ratio needs at least 14 days of data.</small>}
          </section>
          <h3>Backtest equity from 100 USDT</h3>
          <section className="card">
            <Chart points={bt.curve} label={month} />
            <small>With doubled costs: {spct(bt.double_cost_metrics.total_return, 1)}. Holding BTC: {spct(bt.benchmark.total_return, 1)} with a worst drop of {pct(bt.benchmark.max_drawdown, 0)}.</small>
          </section>
          <h3>Other strategies tested</h3>
          <section className="card list">
            {others.map((o) => (
              <div className="row between" key={o.title}>
                <div>{o.title}<small>{o.qualified ? "Passed checks" : "Failed checks"}</small></div>
                <div className="right">{spct(o.total_return, 1)}<small>Sharpe {num(o.sharpe)}</small></div>
              </div>
            ))}
          </section>
        </>
      ) : <div className="card muted">No backtest report found.</div>}
    </>
  );
}

const ACTIONS = {
  pause: ["Pause trading", "The bot stops rebalancing. Open positions and their stop-losses stay in place."],
  resume: ["Resume trading", "The bot checks its records and starts rebalancing again."],
  cancel_orders: ["Cancel all orders", "This cancels every open bot order, including stop-losses on the exchange, and pauses trading. The bot keeps watching stop levels itself until you resume."],
  emergency_stop: ["Emergency stop", "This cancels all bot orders, sells every position the bot holds, and halts trading."],
};

const RISK = {
  target_vol: ["Target volatility", "Higher means larger positions"],
  max_exposure: ["Max invested", "Largest share of equity in coins"],
  stop_pct: ["Emergency stop distance", "How far below the price the stop sits"],
  daily_loss_limit: ["Daily loss limit", "Stops buying for the day"],
  max_drawdown: ["Max drawdown", "Closes positions and halts the bot"],
  max_spread: ["Max spread", "Skips buys when the spread is wider"],
};
const toPct = (v) => String(+(v * 100).toFixed(2));

function Controls({ s, wallet, many, refresh, notify }) {
  const [ask, setAsk] = useState(null);
  const [busy, setBusy] = useState(false);
  const [risk, setRisk] = useState(null);
  const [form, setForm] = useState({});
  const [error, setError] = useState("");

  const accept = (r) => {
    setRisk(r);
    setForm(Object.fromEntries(Object.entries(r.values).map(([k, v]) => [k, toPct(v)])));
  };
  useEffect(() => { api(`/risk?${wallet}`).then(accept).catch((e) => setError(e.message)); }, [wallet]);

  const run = async () => {
    setBusy(true);
    try {
      const r = await api(`/control?${wallet}`, { method: "POST", body: { action: ask, confirm: true } });
      notify({ text: r.message });
      tg?.HapticFeedback?.notificationOccurred("success");
    } catch (e) {
      notify({ text: e.message, bad: true });
    }
    await refresh();
    setBusy(false);
    setAsk(null);
  };

  const changes = risk ? Object.fromEntries(Object.entries(form)
    .filter(([k, v]) => v !== toPct(risk.values[k])).map(([k, v]) => [k, +(Number(v) / 100).toFixed(6)])) : {};
  const invalid = risk && Object.keys(form).some((k) => {
    const v = Number(form[k]) / 100, [lo, hi] = risk.bounds[k];
    return form[k] === "" || !(v >= lo - 1e-9 && v <= hi + 1e-9);
  });
  const save = async (e) => {
    e.preventDefault();
    try {
      accept(await api(`/risk?${wallet}`, { method: "PUT", body: changes }));
      notify({ text: "Risk settings saved." });
    } catch (err) {
      notify({ text: err.message, bad: true });
    }
  };

  return (
    <>
      <h3>{many ? `Controls for ${s.name}` : "Bot controls"}</h3>
      <div className="stack">
        {s.status === "running"
          ? <button className="btn" onClick={() => setAsk("pause")}>Pause trading</button>
          : <button className="btn primary" onClick={() => setAsk("resume")}>Resume trading</button>}
        <button className="btn" onClick={() => setAsk("cancel_orders")}>Cancel all orders</button>
        <button className="btn danger" onClick={() => setAsk("emergency_stop")}>Emergency stop</button>
      </div>
      <h3>Risk settings</h3>
      {error && <div className="banner warn">{error}</div>}
      {risk && (
        <form className="card list" onSubmit={save}>
          {Object.entries(RISK).map(([k, [label, hint]]) => {
            const [lo, hi] = risk.bounds[k];
            const v = Number(form[k]) / 100;
            const bad = form[k] === "" || !(v >= lo - 1e-9 && v <= hi + 1e-9);
            return (
              <label className="row between" key={k}>
                <div>{label}<small className={bad ? "down" : ""}>{bad ? `Enter ${toPct(lo)} to ${toPct(hi)}` : hint}</small></div>
                <span className="input">
                  <input aria-label={`${label} (%)`} type="number" inputMode="decimal" step="any" min={toPct(lo)} max={toPct(hi)} value={form[k]}
                    aria-invalid={bad} onChange={(e) => setForm({ ...form, [k]: e.target.value })} />%
                </span>
              </label>
            );
          })}
          <button className="btn primary" disabled={invalid || !Object.keys(changes).length}>Save settings</button>
        </form>
      )}
      {ask && (
        <div className="overlay" onClick={() => !busy && setAsk(null)}>
          <div className="sheet" role="dialog" aria-modal="true" aria-label={ACTIONS[ask][0]} onClick={(e) => e.stopPropagation()}>
            <h2>{ACTIONS[ask][0]}?</h2>
            <p className="muted">{many && <><b>Only affects {s.name}.</b> </>}{ACTIONS[ask][1]}</p>
            <div className="stack">
              <button className={`btn ${ask === "emergency_stop" ? "danger solid" : "primary"}`} disabled={busy} onClick={run}>
                {busy ? "Working…" : `Confirm: ${ACTIONS[ask][0].toLowerCase()}`}
              </button>
              <button className="btn" disabled={busy} onClick={() => setAsk(null)}>Go back</button>
            </div>
          </div>
        </div>
      )}
    </>
  );
}
