"use client";

import { FormEvent, useCallback, useEffect, useMemo, useRef, useState } from "react";

type Profile = {
  id?: number;
  email: string;
  address: string | null;
  city: string;
  diet: string;
  allergens: string[];
  budget: number | null;
  latitude?: number | null;
  longitude?: number | null;
};

type CartItem = {
  dish_id: string;
  name: string;
  restaurant_name: string;
  quantity: number;
  unit_price: number;
  line_total: number;
};

type Cart = { items: CartItem[]; total: number };
type Preview = {
  items: CartItem[];
  total: number;
  delivery_eta: number;
  confirmation_id: string;
  requires_high_value_confirmation?: boolean;
};
type Order = { id: number; status: string; delivery_eta: number; total?: number };
type Message = { role: "user" | "assistant"; content: string };
type Trace = { name: string; args_summary: string; status: string };
type OrderStatus = {
  id: number;
  status: string;
  created_at: string;
  delivery_eta: number;
};

const configuredApiUrl = process.env.NEXT_PUBLIC_API_URL;
if (process.env.NODE_ENV === "production" && !configuredApiUrl) {
  throw new Error("NEXT_PUBLIC_API_URL must be set for production builds.");
}
const API_URL =
  configuredApiUrl ||
  (process.env.NODE_ENV === "development" ? "http://localhost:8000" : "");
const ALLERGEN_OPTIONS = [
  "peanut",
  "tree_nut",
  "dairy",
  "gluten",
  "soy",
  "egg",
  "shellfish",
];
const STARTER_PROMPTS = [
  "Something comforting, under ₹400",
  "A light Jain-friendly lunch",
  "What’s good for dinner tonight?",
];
const ORDER_STEPS = [
  "PLACED",
  "ACCEPTED",
  "PREPARING",
  "OUT_FOR_DELIVERY",
  "DELIVERED",
];

function money(value: number) {
  return `₹${Number(value || 0).toLocaleString("en-IN")}`;
}

function MessageContent({ content }: { content: string }) {
  return (
    <div className="message-content">
      {content.split("\n").map((line, index) => {
        const suggestion = line.match(/^- \*\*(.+?)\*\*(.*)$/);
        if (suggestion) {
          return (
            <div className="message-suggestion" key={`${index}-${line}`}>
              <span aria-hidden="true">•</span>
              <strong>{suggestion[1]}</strong>
              <span>{suggestion[2]}</span>
            </div>
          );
        }
        return <p key={`${index}-${line}`}>{line || <br />}</p>;
      })}
    </div>
  );
}

async function responseError(response: Response) {
  const body = await response.json().catch(() => null);
  const detail = body?.detail;
  return typeof detail === "string"
    ? detail
    : `Something went wrong (${response.status}). Please try again.`;
}

function streamErrorMessage(data: string) {
  try {
    const payload: unknown = JSON.parse(data);
    if (typeof payload === "string") return payload;
    if (payload && typeof payload === "object") {
      const body = payload as { message?: unknown; detail?: unknown; error?: unknown };
      for (const value of [body.message, body.detail, body.error]) {
        if (typeof value === "string" && value.trim()) return value;
      }
    }
  } catch {
    if (data.trim()) return data.trim();
  }
  return "The server could not complete this request.";
}

export default function Home() {
  const [token, setToken] = useState("");
  const [profile, setProfile] = useState<Profile | null>(null);
  const [cart, setCart] = useState<Cart>({ items: [], total: 0 });
  const [authMode, setAuthMode] = useState<"login" | "signup">("signup");
  const [authError, setAuthError] = useState("");
  const [loading, setLoading] = useState(false);
  const [editingProfile, setEditingProfile] = useState(false);
  const [messages, setMessages] = useState<Message[]>([]);
  const [draft, setDraft] = useState("");
  const [sending, setSending] = useState(false);
  const [streaming, setStreaming] = useState(false);
  const [trace, setTrace] = useState<Trace[]>([]);
  const [traceOpen, setTraceOpen] = useState(false);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [order, setOrder] = useState<Order | null>(null);
  const [orderStatus, setOrderStatus] = useState<OrderStatus | null>(null);
  const [orderError, setOrderError] = useState("");
  const [cartBusy, setCartBusy] = useState("");
  const [error, setError] = useState("");
  const endRef = useRef<HTMLDivElement>(null);

  const authenticatedFetch = useCallback(
    (path: string, init: RequestInit = {}) => {
      const headers = new Headers(init.headers);
      headers.set("Authorization", `Bearer ${token}`);
      if (init.body && !headers.has("Content-Type")) {
        headers.set("Content-Type", "application/json");
      }
      return fetch(`${API_URL}${path}`, { ...init, headers });
    },
    [token],
  );

  const refreshCart = useCallback(async () => {
    if (!token) return;
    const response = await authenticatedFetch("/api/cart");
    if (!response.ok) throw new Error(await responseError(response));
    setCart(await response.json());
  }, [authenticatedFetch, token]);

  useEffect(() => {
    const storedToken = window.localStorage.getItem("twiggy-token");
    if (storedToken) window.setTimeout(() => setToken(storedToken), 0);
  }, []);

  useEffect(() => {
    if (!token) return;
    let active = true;
    Promise.all([
      authenticatedFetch("/api/auth/profile"),
      authenticatedFetch("/api/cart"),
    ])
      .then(async ([profileResponse, cartResponse]) => {
        if (!profileResponse.ok || !cartResponse.ok) {
          throw new Error("Your session has expired. Please sign in again.");
        }
        const [nextProfile, nextCart] = await Promise.all([
          profileResponse.json(),
          cartResponse.json(),
        ]);
        if (active) {
          setProfile(nextProfile);
          setCart(nextCart);
        }
      })
      .catch((cause: Error) => {
        if (active) setError(cause.message);
      });
    return () => {
      active = false;
    };
  }, [authenticatedFetch, token]);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [messages, streaming]);

  useEffect(() => {
    if (!token || !order?.id) return;
    const controller = new AbortController();
    let active = true;
    (async () => {
      try {
        const response = await authenticatedFetch(
          `/api/orders/${order.id}/stream`,
          { signal: controller.signal },
        );
        if (!response.ok) throw new Error(await responseError(response));
        if (!response.body) throw new Error("Live tracking is unavailable.");
        const reader = response.body.getReader();
        const decoder = new TextDecoder();
        let buffer = "";
        let streamFailed = false;
        while (active) {
          const { done, value } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true });
          const frames = buffer.split(/\r?\n\r?\n/);
          buffer = frames.pop() || "";
          for (const frame of frames) {
            const eventName = frame.match(/^event:\s*(.+)$/m)?.[1]?.trim();
            const data = frame
              .split(/\r?\n/)
              .filter((line) => line.startsWith("data:"))
              .map((line) => line.slice(5).trim())
              .join("\n");
            if (eventName === "error" && data) {
              setOrderError(streamErrorMessage(data));
              setOrderStatus(null);
              streamFailed = true;
              break;
            }
            if (eventName === "order_status" && data) {
              setOrderStatus(JSON.parse(data) as OrderStatus);
            }
          }
          if (streamFailed) {
            await reader.cancel();
            break;
          }
        }
      } catch (cause) {
        if (active && !(cause instanceof DOMException && cause.name === "AbortError")) {
          setOrderError(cause instanceof Error ? cause.message : "Tracking disconnected.");
        }
      }
    })();
    return () => {
      active = false;
      controller.abort();
    };
  }, [authenticatedFetch, order?.id, token]);

  const handleAuth = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setLoading(true);
    setAuthError("");
    const data = new FormData(event.currentTarget);
    const payload: Record<string, unknown> = {
      email: String(data.get("email") || "").trim(),
      password: String(data.get("password") || ""),
    };
    if (authMode === "signup") {
      payload.city = String(data.get("city") || "").trim();
      payload.address = String(data.get("address") || "").trim();
      payload.diet = String(data.get("diet") || "veg");
      payload.budget = Number(data.get("budget") || 500);
      payload.allergens = [];
    }
    try {
      const response = await fetch(`${API_URL}/api/auth/${authMode}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (!response.ok) throw new Error(await responseError(response));
      const result = await response.json();
      window.localStorage.setItem("twiggy-token", result.token);
      setToken(result.token);
      setProfile(result.user);
      setError("");
      setLoading(false);
    } catch (cause) {
      setAuthError(cause instanceof Error ? cause.message : "Unable to sign in.");
      setLoading(false);
    }
  };

  const signOut = () => {
    window.localStorage.removeItem("twiggy-token");
    setToken("");
    setProfile(null);
    setMessages([]);
    setCart({ items: [], total: 0 });
    setPreview(null);
    setOrder(null);
  };

  const saveProfile = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!profile) return;
    const form = new FormData(event.currentTarget);
    const selectedAllergens = ALLERGEN_OPTIONS.filter((item) =>
      form.getAll("allergens").includes(item),
    );
    const nextProfile = {
      address: String(form.get("address") || "").trim(),
      city: String(form.get("city") || "").trim(),
      diet: String(form.get("diet") || "veg"),
      allergens: selectedAllergens,
      budget: Number(form.get("budget") || 0) || null,
    };
    setLoading(true);
    setError("");
    try {
      const response = await authenticatedFetch("/api/auth/profile", {
        method: "PATCH",
        body: JSON.stringify(nextProfile),
      });
      if (!response.ok) throw new Error(await responseError(response));
      setProfile(await response.json());
      setEditingProfile(false);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not save your profile.");
    } finally {
      setLoading(false);
    }
  };

  const updateCart = async (dishId: string, action: "add" | "remove", item?: CartItem) => {
    setCartBusy(dishId);
    setError("");
    try {
      if (action === "add") {
        const response = await authenticatedFetch("/api/cart/items", {
          method: "POST",
          body: JSON.stringify({ dish_id: dishId, quantity: 1 }),
        });
        if (!response.ok) throw new Error(await responseError(response));
        setCart(await response.json());
      } else if (item && item.quantity > 1) {
        const response = await authenticatedFetch(
          `/api/cart/items/${encodeURIComponent(dishId)}`,
          {
            method: "PATCH",
            body: JSON.stringify({ quantity: item.quantity - 1 }),
          },
        );
        if (!response.ok) throw new Error(await responseError(response));
        setCart(await response.json());
      } else {
        const response = await authenticatedFetch(
          `/api/cart/items/${encodeURIComponent(dishId)}`,
          { method: "DELETE" },
        );
        if (!response.ok) throw new Error(await responseError(response));
        setCart(await response.json());
      }
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not update your cart.");
      refreshCart().catch(() => undefined);
    } finally {
      setCartBusy("");
    }
  };

  const submitChat = async (event?: FormEvent, override?: string, confirmationId?: string) => {
    event?.preventDefault();
    const message = override ?? draft.trim();
    if (!message || sending) return;
    setError("");
    setSending(true);
    setPreview(null);
    setTrace([]);
    setTraceOpen(false);
    const history = [...messages, { role: "user" as const, content: message }];
    setMessages([...history, { role: "assistant", content: "" }]);
    setDraft("");
    setStreaming(true);
    const updateAssistant = (chunk: string) => {
      setMessages((current) => {
        const updated = [...current];
        const last = updated[updated.length - 1];
        if (last?.role === "assistant") {
          updated[updated.length - 1] = { ...last, content: last.content + chunk };
        }
        return updated;
      });
    };
    const replaceAssistant = (content: string) => {
      setMessages((current) => {
        const updated = [...current];
        const last = updated[updated.length - 1];
        if (last?.role === "assistant") {
          updated[updated.length - 1] = { ...last, content };
        }
        return updated;
      });
    };
    try {
      const response = await authenticatedFetch("/api/chat", {
        method: "POST",
        body: JSON.stringify({
          message,
          history: history.slice(0, -1),
          ...(confirmationId ? { confirmation_id: confirmationId } : {}),
        }),
      });
      if (!response.ok) throw new Error(await responseError(response));
      if (!response.body) throw new Error("Your browser could not open the chat stream.");
      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      let streamFailure = "";
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const frames = buffer.split(/\r?\n\r?\n/);
        buffer = frames.pop() || "";
        for (const frame of frames) {
          const eventName = frame.match(/^event:\s*(.+)$/m)?.[1]?.trim();
          const data = frame
            .split(/\r?\n/)
            .filter((line) => line.startsWith("data:"))
            .map((line) => line.slice(5).trim())
            .join("\n");
          if (!eventName || !data) continue;
          if (eventName === "error") {
            streamFailure = streamErrorMessage(data);
            setError(streamFailure);
            replaceAssistant(streamFailure);
            break;
          }
          const parsed = JSON.parse(data);
          if (eventName === "message" && typeof parsed.text === "string") {
            updateAssistant(parsed.text);
          } else if (eventName === "tool_call") {
            setTrace((current) => [...current, parsed as Trace]);
          } else if (eventName === "state") {
            if (parsed.cart) setCart(parsed.cart);
            if (parsed.preview !== undefined) setPreview(parsed.preview);
            if (parsed.order) {
              setOrderStatus(null);
              setOrderError("");
              setOrder(parsed.order);
            }
          } else if (eventName === "done") {
            if (parsed.cart) setCart(parsed.cart);
            if (parsed.preview !== undefined) setPreview(parsed.preview);
            if (parsed.order) {
              setOrderStatus(null);
              setOrderError("");
              setOrder(parsed.order);
            }
          }
        }
        if (streamFailure) {
          await reader.cancel();
          break;
        }
      }
      await refreshCart().catch(() => undefined);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "The chat could not be completed.");
      replaceAssistant(cause instanceof Error ? cause.message : "The chat could not be completed.");
    } finally {
      setSending(false);
      setStreaming(false);
    }
  };

  const beginConfirmation = () => {
    if (!preview?.confirmation_id) return;
    const confirmationText = preview.requires_high_value_confirmation
      ? "Yes, place order and confirm high value"
      : "Yes, place order";
    void submitChat(undefined, confirmationText, preview.confirmation_id);
  };

  const dietaryLabel = useMemo(
    () => profile?.diet?.replace(/^./, (letter) => letter.toUpperCase()) || "Veg",
    [profile?.diet],
  );

  if (!token || !profile) {
    return (
      <main className="auth-screen">
        <div className="auth-visual">
          <div className="brand brand-light"><span className="brand-mark">t</span> twiggy</div>
          <div className="auth-copy">
            <span className="eyebrow light-eyebrow">YOUR TABLE, YOUR WAY</span>
            <h1>Good food,<br />without the guesswork.</h1>
            <p>A thoughtful food companion that knows what you love, what you avoid, and what feels right.</p>
            <div className="auth-perks">
              <span><b>✦</b> Made for your preferences</span>
              <span><b>⌁</b> A little help, never a hard sell</span>
            </div>
          </div>
          <div className="auth-note">A more considered kind of craving.</div>
        </div>
        <section className="auth-panel">
          <div className="mobile-brand brand"><span className="brand-mark">t</span> twiggy</div>
          <div className="auth-form-wrap">
            <span className="eyebrow">WELCOME TO YOUR FOOD SPACE</span>
            <h2>{authMode === "signup" ? "Let’s make it personal." : "Welcome back."}</h2>
            <p className="muted auth-intro">
              {authMode === "signup"
                ? "A few details help us find food that feels like you."
                : "Your next lovely meal is just around the corner."}
            </p>
            <form className="stack-form" onSubmit={handleAuth}>
              <label>Email address<input name="email" type="email" autoComplete="email" placeholder="you@example.com" required /></label>
              <label>Password<input name="password" type="password" autoComplete={authMode === "signup" ? "new-password" : "current-password"} placeholder={authMode === "signup" ? "At least 12 characters" : "Your password"} minLength={authMode === "signup" ? 12 : 1} required /></label>
              {authMode === "signup" && (
                <>
                  <div className="field-row">
                    <label>Your city<input name="city" placeholder="e.g. Bengaluru" required /></label>
                    <label>Food style<select name="diet" defaultValue="veg"><option value="veg">Vegetarian</option><option value="jain">Jain</option><option value="eggetarian">Eggetarian</option><option value="nonveg">Non-vegetarian</option></select></label>
                  </div>
                  <label>Delivery address<input name="address" placeholder="Street, area, landmark (optional)" /></label>
                  <label>Typical meal budget <span className="label-optional">· optional</span><div className="input-prefix"><span>₹</span><input name="budget" type="number" min="0" placeholder="500" /></div></label>
                </>
              )}
              {authError && <div className="inline-error">{authError}</div>}
              <button className="button button-primary full-button" type="submit" disabled={loading}>
                {loading ? "One moment…" : authMode === "signup" ? "Create my space" : "Sign in"} <span aria-hidden>→</span>
              </button>
            </form>
            <p className="auth-switch">
              {authMode === "signup" ? "Already have a space?" : "New to Twiggy?"}{" "}
              <button type="button" onClick={() => { setAuthMode(authMode === "signup" ? "login" : "signup"); setAuthError(""); }}>
                {authMode === "signup" ? "Sign in" : "Create an account"}
              </button>
            </p>
            <p className="privacy-note">Your preferences stay yours. Always.</p>
          </div>
        </section>
      </main>
    );
  }

  const currentOrderStatus = orderStatus?.id === order?.id ? orderStatus : null;
  const liveStatus = currentOrderStatus?.status || order?.status || "PLACED";
  const statusIndex = Math.max(0, ORDER_STEPS.indexOf(liveStatus));

  return (
    <main className="workspace">
      <aside className="sidebar">
        <a className="brand" href="#" aria-label="Twiggy home"><span className="brand-mark">t</span> twiggy<span className="brand-period">.</span></a>
        <div className="sidebar-label">YOUR SPACE</div>
        <button className="profile-card" type="button" onClick={() => setEditingProfile(true)}>
          <span className="avatar">{profile.email.slice(0, 1).toUpperCase()}</span>
          <span className="profile-card-copy"><strong>{profile.email.split("@")[0]}</strong><small>{profile.city || "Set your city"}</small></span>
          <span className="chevron">⌄</span>
        </button>
        <div className="sidebar-divider" />
        <div className="sidebar-label">YOUR TABLE</div>
        <div className="preference-list">
          <div className="preference-row"><span className="preference-icon">⌂</span><span><small>Eating</small><strong>{dietaryLabel}</strong></span></div>
          <div className="preference-row"><span className="preference-icon">◎</span><span><small>Meal budget</small><strong>{profile.budget ? `Up to ${money(profile.budget)}` : "Flexible"}</strong></span></div>
          <div className="preference-row"><span className="preference-icon">♡</span><span><small>Avoiding</small><strong>{profile.allergens?.length ? profile.allergens.join(", ") : "No allergens"}</strong></span></div>
        </div>
        <button type="button" className="edit-preferences" onClick={() => setEditingProfile(true)}>Edit your preferences <span>↗</span></button>
        <div className="sidebar-bottom">
          <div className="made-for-you"><span>✦</span><p><strong>A little more you.</strong><br />Every suggestion is made around your preferences.</p></div>
          <button className="sign-out" type="button" onClick={signOut}>↗ <span>Sign out</span></button>
        </div>
      </aside>

      <section className="main-panel">
        <header className="topbar">
          <div className="breadcrumbs"><span>Workspace</span><span className="crumb-slash">/</span><strong>Food companion</strong></div>
          <div className="topbar-right"><span className="status-dot" /> <span>Made for your taste</span><button className="mobile-profile" type="button" onClick={() => setEditingProfile(true)}>☻</button></div>
        </header>
        <div className="conversation">
          <div className="conversation-heading">
            <div><div className="eyebrow">YOUR EVERYDAY FOOD COMPANION</div><h1>What sounds good?</h1><p>Tell me what you’re in the mood for. I’ll find something that fits.</p></div>
            <div className="today-pill"><span>✳</span> A fresh start</div>
          </div>
          {messages.length === 0 ? (
            <div className="welcome-content">
              <div className="welcome-art"><span className="art-sun">✳</span><span className="art-bowl">◡</span><span className="art-leaf">⌁</span></div>
              <div className="welcome-title">A good meal starts with a little conversation.</div>
              <p className="welcome-subtitle">I’ll keep your {profile.diet} preferences and {profile.allergens?.length ? "allergen needs" : "budget"} in mind.</p>
              <div className="prompt-grid">{STARTER_PROMPTS.map((prompt, index) => <button key={prompt} type="button" className="prompt-chip" onClick={() => void submitChat(undefined, prompt)}><span>{["✳", "◒", "⌁"][index]}</span>{prompt}<b>↗</b></button>)}</div>
            </div>
          ) : (
            <div className="message-list">
              {messages.map((message, index) => (
                <div key={`${index}-${message.role}`} className={`message-row ${message.role}`}>
                  {message.role === "assistant" && <span className="assistant-avatar">t</span>}
                  <div className="message-bubble">
                    {message.content ? (
                      message.role === "assistant" ? (
                        <MessageContent content={message.content} />
                      ) : (
                        <p>{message.content}</p>
                      )
                    ) : <div className="typing-dots"><i /><i /><i /></div>}
                    {message.role === "assistant" && index === messages.length - 1 && preview && <OrderPreview preview={preview} onConfirm={beginConfirmation} />}
                  </div>
                </div>
              ))}
              {trace.length > 0 && <div className="trace-wrap"><button className="trace-toggle" type="button" onClick={() => setTraceOpen(!traceOpen)}><span>⌁</span> {trace.length} kitchen {trace.length === 1 ? "step" : "steps"} <span className="trace-chevron">{traceOpen ? "⌃" : "⌄"}</span></button>{traceOpen && <div className="trace-content">{trace.map((step, index) => <div className="trace-step" key={`${step.name}-${index}`}><span className="trace-status">{step.status === "complete" ? "✓" : step.status === "error" ? "!" : "·"}</span><span><strong>{step.name.replaceAll("_", " ")}</strong><small>{step.args_summary}</small></span><small className="trace-state">{step.status}</small></div>)}</div>}</div>}
              <div ref={endRef} />
            </div>
          )}
          {error && <div className="workspace-error"><span>{error}</span><button type="button" onClick={() => setError("")}>Dismiss</button></div>}
          <div className="composer-wrap">
            {preview && <div className="confirm-hint"><span>✦</span> Take a moment to review your order before confirming.</div>}
            <form className="composer" onSubmit={(event) => void submitChat(event)}>
              <span className="composer-sparkle">✳</span>
              <input value={draft} onChange={(event) => setDraft(event.target.value)} placeholder="Tell me what you’re craving…" aria-label="Your message" disabled={sending} />
              <button type="submit" disabled={!draft.trim() || sending} aria-label="Send message">{sending ? <span className="send-spinner" /> : "↑"}</button>
            </form>
            <div className="composer-foot"><span>Thoughtful suggestions, always on your terms.</span><span><kbd>↵</kbd> to send</span></div>
          </div>
        </div>
      </section>

      <aside className="right-panel">
        <div className="right-heading"><div><span className="eyebrow">YOUR ORDER</span><h2>Your basket <span className="item-count">{cart.items.length}</span></h2></div><span className="bag-icon">▱</span></div>
        {cart.items.length ? (
          <>
            <div className="cart-items">{cart.items.map((item) => <div className="cart-line" key={item.dish_id}><div className="dish-thumb">{item.name?.toLowerCase().includes("rice") ? "🍚" : item.name?.toLowerCase().includes("paneer") ? "🍲" : "🥗"}</div><div className="cart-item-copy"><strong>{item.name}</strong><small>{item.restaurant_name}</small><b>{money(item.unit_price)}</b></div><div className="quantity-stepper"><button type="button" aria-label={`Remove one ${item.name}`} disabled={cartBusy === item.dish_id} onClick={() => void updateCart(item.dish_id, "remove", item)}>−</button><span>{item.quantity}</span><button type="button" aria-label={`Add one ${item.name}`} disabled={cartBusy === item.dish_id} onClick={() => void updateCart(item.dish_id, "add", item)}>+</button></div></div>)}</div>
            <div className="cart-summary"><div><span>Subtotal</span><strong>{money(cart.total)}</strong></div><div><span>Delivery</span><strong className="delivery-free">Calculated at checkout</strong></div><div className="cart-total"><span>Total</span><strong>{money(cart.total)}</strong></div></div>
            <p className="cart-note"><span>✦</span> Your food preferences are checked with every order.</p>
          </>
        ) : (
          <div className="empty-cart"><div className="empty-cart-art"><span>♧</span></div><strong>A little room for something lovely.</strong><p>Your basket is empty. Ask your companion for a suggestion, or add a dish you love.</p></div>
        )}
        {order && <div className="order-card"><div className="order-card-heading"><span className="live-dot" /> <span>ORDER #{order.id}</span><span className="live-label">{orderError ? "PAUSED" : "LIVE"}</span></div><strong>Your meal is on its way</strong><p>{currentOrderStatus ? `Placed ${new Date(currentOrderStatus.created_at).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}` : `Estimated in ${order.delivery_eta} min`}</p>{orderError ? <div className="tracking-error">{orderError}</div> : <div className="order-timeline">{ORDER_STEPS.map((step, index) => <div key={step} className={`order-step ${index <= statusIndex ? "done" : ""} ${index === statusIndex ? "current" : ""}`}><span className="step-dot">{index < statusIndex ? "✓" : ""}</span><small>{step.replaceAll("_", " ")}</small></div>)}</div>}</div>}
        <div className="help-card"><span className="help-icon">✳</span><div><strong>Need a hand?</strong><p>Your companion is here for the little decisions.</p></div><span className="help-arrow">↗</span></div>
        <div className="side-footer">A thoughtful meal, one conversation at a time.</div>
      </aside>

      {editingProfile && <div className="modal-backdrop" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) setEditingProfile(false); }}><section className="profile-modal" role="dialog" aria-modal="true" aria-labelledby="profile-title"><div className="modal-heading"><div><span className="eyebrow">YOUR TABLE, YOUR RULES</span><h2 id="profile-title">Your food profile</h2><p>We’ll use these details to make better suggestions.</p></div><button type="button" className="modal-close" aria-label="Close" onClick={() => setEditingProfile(false)}>×</button></div><form className="stack-form profile-form" onSubmit={(event) => void saveProfile(event)}><label>Email address<input value={profile.email} readOnly /></label><label>Delivery address<input name="address" defaultValue={profile.address || ""} placeholder="Street, area, landmark" /></label><div className="field-row"><label>Your city<input name="city" defaultValue={profile.city || ""} required /></label><label>Food style<select name="diet" defaultValue={profile.diet || "veg"}><option value="veg">Vegetarian</option><option value="jain">Jain</option><option value="eggetarian">Eggetarian</option><option value="nonveg">Non-vegetarian</option></select></label></div><label>Typical meal budget<div className="input-prefix"><span>₹</span><input name="budget" type="number" min="0" defaultValue={profile.budget ?? ""} placeholder="Flexible" /></div></label><fieldset className="allergen-field"><legend>Anything to avoid?</legend><p>We’ll keep these ingredients off your plate.</p><div className="allergen-grid">{ALLERGEN_OPTIONS.map((allergen) => <label key={allergen} className="check-chip"><input type="checkbox" name="allergens" value={allergen} defaultChecked={profile.allergens?.includes(allergen)} /><span>{allergen.replace("_", " ")}</span></label>)}</div></fieldset>{error && <div className="inline-error">{error}</div>}<div className="modal-actions"><button type="button" className="button button-quiet" onClick={() => setEditingProfile(false)}>Cancel</button><button type="submit" className="button button-primary" disabled={loading}>{loading ? "Saving…" : "Save preferences"}</button></div></form></section></div>}
    </main>
  );
}

function OrderPreview({ preview, onConfirm }: { preview: Preview; onConfirm: () => void }) {
  const highValue = Boolean(preview.requires_high_value_confirmation);
  return (
    <div className="preview-card">
      <div className="preview-heading"><span className="preview-check">✓</span><div><strong>Here’s your order preview</strong><small>A final check before anything is placed.</small></div></div>
      <div className="preview-lines">{preview.items?.map((item) => <div key={item.dish_id}><span>{item.quantity} × {item.name}<small>{item.restaurant_name}</small></span><strong>{money(item.line_total)}</strong></div>)}</div>
      <div className="preview-total"><span>Total</span><strong>{money(preview.total)}</strong></div>
      <div className="preview-eta"><span>⌁</span> Estimated delivery <strong>{preview.delivery_eta} min</strong></div>
      {highValue && <div className="high-value-note">This is a higher-value order. Your explicit confirmation is required.</div>}
      <button className="button button-primary confirm-button" type="button" onClick={onConfirm}>{highValue ? "Yes, place order · confirm high value" : "Yes, place order"} <span>→</span></button>
      <small className="preview-safety">Nothing is ordered until you press this button.</small>
    </div>
  );
}
