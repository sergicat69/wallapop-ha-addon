const CLIENT_VERSION = "2.19.0";

const state = {
  profiles: [],
  bambuData: null,
  salesOngoing: [],
  orders3d: [],
  expenses: [],
  rates3d: { filament_eur_kg: 11, electricity_eur_h: 0.06, wear_eur_h: 0.15, labor_eur_h: 10, packaging_eur: 0.5 },
  orderFilter: "all",
  monthFilter: "all",
  scannedExpenses: [],
  publishPhotos: [],
  editPhotos: [],
  userHash: "",
  igFile: null,
  igUrl: "",
  igB64: "",
  igFormat: "feed",
  republishDays: 20,
  conversations: [],
  items: [],
  categories: [],
  stats: null,
  activeConv: null,
  activeMessages: [],
  activeItem: null,
  chatFilter: "all",
  itemFilter: "all",
  sendingReply: false,
  aiConfigured: false,
  aiEnabled: false,
  autoReplyEnabled: false,
  loggedIn: false,
  currentTab: "dashboard",
  lastVisibleAt: Date.now(),
  pendingConvId: new URLSearchParams(window.location.search).get("conv") || "",
};

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

if ("serviceWorker" in navigator) {
  navigator.serviceWorker
    .register(`./sw.js?v=${CLIENT_VERSION}`)
    .then((reg) => reg.update())
    .catch(() => {});
  navigator.serviceWorker.addEventListener("message", (event) => {
    const msg = event.data || {};
    if (msg.type === "OPEN_CHAT" && msg.conv_id) {
      openChatById(msg.conv_id);
    }
  });
}

function showToast(msg, ms = 3000) {
  const el = $("#toast");
  el.textContent = msg;
  el.classList.remove("hidden");
  clearTimeout(showToast._t);
  showToast._t = setTimeout(() => el.classList.add("hidden"), ms);
}

async function api(path, opts = {}) {
  const res = await fetch(`./api/${path}`, {
    credentials: "same-origin",
    ...opts,
  });
  const data = await res.json().catch(() => ({ ok: false, error: `HTTP ${res.status}` }));
  if (res.status === 401 && path !== "auth/login" && path !== "status") {
    const auth = await fetch("./api/auth/status").then((r) => r.json()).catch(() => ({}));
    if (auth.password_required && !auth.authenticated) {
      showLock();
      throw new Error("Sesión expirada");
    }
  }
  return data;
}

function showLock() {
  $("#app").classList.add("hidden");
  $("#lock-screen").classList.remove("hidden");
}

function showApp() {
  $("#lock-screen").classList.add("hidden");
  $("#app").classList.remove("hidden");
}

function formatTime(ts) {
  if (!ts) return "";
  const d = new Date(ts);
  const diffDays = Math.floor((Date.now() - ts) / 86400000);
  if (diffDays === 0) return d.toLocaleTimeString("es-ES", { hour: "2-digit", minute: "2-digit" });
  if (diffDays < 7) return `hace ${diffDays}d`;
  return d.toLocaleDateString("es-ES", { day: "2-digit", month: "short" });
}

function escapeHtml(s) {
  return String(s ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

// Resize image client-side for fast Gemini Vision calls
async function compressImageForAI(file, maxSide = 1024) {
  return new Promise((resolve) => {
    const img = new Image();
    img.onload = () => {
      const scale = Math.min(1, maxSide / Math.max(img.width, img.height));
      const canvas = document.createElement("canvas");
      canvas.width = Math.round(img.width * scale);
      canvas.height = Math.round(img.height * scale);
      canvas.getContext("2d").drawImage(img, 0, 0, canvas.width, canvas.height);
      canvas.toBlob((blob) => resolve(blob || file), "image/jpeg", 0.82);
    };
    img.onerror = () => resolve(file);
    img.src = URL.createObjectURL(file);
  });
}

function fmtEur(v) {
  return `${Number(v || 0).toFixed(2).replace(".", ",")} €`;
}

// --- Modals & Android Back Navigation ---
const MODAL_IDS = ["chat-modal", "bulk-modal", "edit-modal", "order-modal", "expense-modal", "rates-modal", "quote-modal", "business-modal", "ig-modal", "bambu-studio-modal", "bambu-link-modal", "sale-label-modal", "calendar-modal", "changelog-modal"];

function openModal(id) {
  const el = $(`#${id}`);
  if (!el) return;
  if (el.classList.contains("hidden")) {
    el.classList.remove("hidden");
    try { history.pushState({ modal: id }, ""); } catch (_) {}
  }
}

function closeModal(id) {
  const el = $(`#${id}`);
  if (el) el.classList.add("hidden");
  if (id === "chat-modal") state.activeConv = null;
  if (id === "edit-modal") state.activeItem = null;
}

window.addEventListener("popstate", () => {
  for (let i = MODAL_IDS.length - 1; i >= 0; i--) {
    const id = MODAL_IDS[i];
    const el = $(`#${id}`);
    if (el && !el.classList.contains("hidden")) {
      closeModal(id);
      return;
    }
  }
  if (state.currentTab !== "dashboard") {
    switchTab("dashboard", true);
  }
});

// --- Tabs ---
function switchTab(name, fromPop = false) {
  const prev = state.currentTab;
  state.currentTab = name;
  $$(".tab-btn").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
  $$(".tab-panel").forEach((p) => p.classList.toggle("active", p.id === `tab-${name}`));
  if (!fromPop && name !== "dashboard" && prev === "dashboard") {
    try { history.pushState({ tab: name }, ""); } catch (_) {}
  }
  if (name === "dashboard") { loadOrders3D(); loadBambu(); loadDashSales(); loadUptime(); loadHaHealth(); }
  if (name === "chats" && state.loggedIn && !state.conversations.length) loadInbox();
  if (name === "items" && state.loggedIn && !state.items.length) loadItems();
  if (name === "publish" && state.loggedIn) {
    if (!state.categories.length) loadCategories();
    loadScheduled();
  }
  if (name === "settings") loadSettings();
}

$$(".tab-btn").forEach((btn) => btn.addEventListener("click", () => switchTab(btn.dataset.tab)));

function renderAiPill() {
  const pill = $("#ai-pill");
  if (!state.aiConfigured) {
    pill.classList.add("hidden");
    return;
  }
  pill.classList.remove("hidden");
  pill.classList.toggle("ai-on", state.aiEnabled);
  pill.classList.toggle("ai-off", !state.aiEnabled);
  pill.textContent = state.aiEnabled ? "✨ IA ON" : "IA OFF";
}

function renderAutoPill() {
  const pill = $("#auto-pill");
  if (!state.aiConfigured) {
    pill.classList.add("hidden");
    return;
  }
  pill.classList.remove("hidden");
  pill.classList.toggle("auto-on", state.autoReplyEnabled);
  pill.classList.toggle("auto-off", !state.autoReplyEnabled);
  pill.textContent = state.autoReplyEnabled ? "🤖 Auto ON" : "Auto OFF";
}

$("#auto-pill").addEventListener("click", async () => {
  if (!state.aiConfigured) return;
  const next = !state.autoReplyEnabled;
  const data = await api("settings", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ auto_reply_enabled: next }),
  });
  if (data.ok) {
    state.autoReplyEnabled = Boolean(data.auto_reply_enabled);
    renderAutoPill();
    const chk = $("#set-auto-reply");
    if (chk) chk.checked = state.autoReplyEnabled;
    showToast(state.autoReplyEnabled ? "Auto-piloto activado 🤖" : "Auto-piloto desactivado");
  }
});

$("#ai-pill").addEventListener("click", async () => {
  if (!state.aiConfigured) return;
  const next = !state.aiEnabled;
  const data = await api("settings", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ai_active: next }),
  });
  if (data.ok) {
    state.aiEnabled = Boolean(data.ai_enabled);
    state.autoReplyEnabled = Boolean(data.auto_reply_enabled);
    renderAiPill();
    renderAutoPill();
    showToast(state.aiEnabled ? "IA activada ✨" : "IA desactivada");
  }
});

// --- Status & Settings ---
async function loadStatus() {
  const pill = $("#status-pill");
  const details = $("#session-details");
  const data = await api("status");
  state.loggedIn = Boolean(data.logged_in && data.verified);
  state.userHash = data.user_hash || state.userHash || "";
  state.aiConfigured = Boolean(data.ai_configured);
  state.aiEnabled = Boolean(data.ai_enabled);
  state.autoReplyEnabled = Boolean(data.auto_reply_enabled);
  renderAiPill();
  renderAutoPill();
  $("#btn-logout-wp").classList.toggle("hidden", !data.logged_in);

  if (data.logged_in && data.verified) {
    const unreadVal = state.conversations.length
      ? state.conversations.reduce((acc, c) => acc + (c.unread || 0), 0)
      : (data.unread_count || 0);
    pill.textContent = `Conectado · ${unreadVal} sin leer`;
    pill.className = "status-pill ok";
    details.innerHTML = `✅ Sesión activa (${escapeHtml(data.source || "browser")})<br/>Token actual hasta: ${escapeHtml(data.expiry || "auto-renovable")}`;
    updateBadge(unreadVal);
  } else if (data.logged_in) {
    pill.textContent = "Sesión caducada";
    pill.className = "status-pill warn";
    details.textContent = "⚠️ Hay una sesión guardada pero Wallapop no la acepta. Pega cookies nuevas abajo.";
  } else {
    pill.textContent = "Sin sesión de Wallapop";
    pill.className = "status-pill warn";
    details.textContent = "No has iniciado sesión todavía. Pega tus cookies abajo para empezar.";
  }
  return state.loggedIn;
}

function urlBase64ToUint8Array(base64String) {
  const padding = "=".repeat((4 - (base64String.length % 4)) % 4);
  const base64 = (base64String + padding).replace(/-/g, "+").replace(/_/g, "/");
  const raw = atob(base64);
  const out = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i);
  return out;
}

async function loadPushStatus() {
  const box = $("#push-status");
  if (!("serviceWorker" in navigator) || !("PushManager" in window)) {
    box.textContent = "Este navegador no soporta Web Push (ábrela desde https://wallapop.crgstudio.es instalada en el móvil).";
    $("#btn-enable-push").disabled = true;
    return;
  }
  const info = await api("push/vapid-public-key");
  if (!info.ok || !info.available) {
    box.textContent = "Web Push no disponible en el servidor.";
    return;
  }
  const reg = await navigator.serviceWorker.ready;
  const sub = await reg.pushManager.getSubscription();
  if (sub) {
    box.textContent = `✅ Notificaciones activas en este móvil (${info.subscriptions_count || 1} dispositivo/s).`;
    $("#btn-enable-push").textContent = "Desactivar aquí";
  } else {
    box.textContent = `Desactivadas en este móvil (${info.subscriptions_count || 0} dispositivo/s activos).`;
    $("#btn-enable-push").textContent = "Activar avisos aquí";
  }
}

$("#btn-enable-push").addEventListener("click", async () => {
  if (!("serviceWorker" in navigator) || !("PushManager" in window)) {
    return showToast("Ábrela en Chrome por HTTPS para activar notificaciones");
  }
  const reg = await navigator.serviceWorker.ready;
  const existing = await reg.pushManager.getSubscription();
  if (existing) {
    await api("push/unsubscribe", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ endpoint: existing.endpoint }),
    });
    await existing.unsubscribe();
    showToast("Notificaciones desactivadas en este móvil");
    return loadPushStatus();
  }
  const perm = await Notification.requestPermission();
  if (perm !== "granted") {
    return showToast("Permiso de notificaciones denegado en el navegador", 4000);
  }
  const info = await api("push/vapid-public-key");
  if (!info.ok || !info.public_key) return showToast("Error obteniendo clave VAPID");
  const sub = await reg.pushManager.subscribe({
    userVisibleOnly: true,
    applicationServerKey: urlBase64ToUint8Array(info.public_key),
  });
  const res = await api("push/subscribe", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(sub.toJSON()),
  });
  if (res.ok) {
    showToast("¡Notificaciones activadas en esta app! 🔔");
    loadPushStatus();
  } else {
    showToast(res.error || "Error activando notificaciones");
  }
});

$("#btn-test-push").addEventListener("click", async () => {
  const data = await api("push/test", { method: "POST" });
  showToast(data.ok ? "Notificación de prueba enviada 🔔" : (data.message || "Activa primero los avisos en este móvil"), 3500);
});

function renderAiUsage(u) {
  const box = $("#ai-usage-box");
  if (!box || !u) return;
  const est = Number(u.estimated_eur || 0);
  const bud = Math.max(0.5, Number(u.budget_eur || 5));
  const pct = Math.min(100, Math.round((est / bud) * 100));
  $("#ai-usage-summary").textContent = `Consumo (${u.month}): ${u.image_calls || 0} fotos · ${u.text_calls || 0} textos`;
  $("#ai-usage-cost").textContent = `~${fmtEur(est)} / ${fmtEur(bud)}`;
  $("#ai-usage-fill").style.width = `${pct}%`;
  $("#set-ai-budget").value = String(bud);
  box.classList.remove("hidden");
}

async function loadSettings() {
  loadPushStatus().catch(() => {});
  loadProfiles().catch(() => {});
  const data = await api("settings");
  if (!data.ok) return;
  $("#set-gemini-key").value = data.ai_configured ? "********" : "";
  const hint = $("#gemini-key-hint");
  if (hint) {
    if (data.gemini_key_last4) {
      hint.textContent = `Clave activa terminada en ...${data.gemini_key_last4}`;
      hint.classList.remove("hidden");
    } else {
      hint.classList.add("hidden");
    }
  }
  if (data.ai_configured && data.ai_usage) {
    renderAiUsage(data.ai_usage);
  }
  if ($("#set-ig-token")) {
    $("#set-ig-token").value = data.ig_configured ? "********" : "";
    $("#set-ig-account-id").value = data.ig_account_id || "";
    $("#ig-conn-status").textContent = data.ig_configured
      ? `✅ Conectado: ${data.ig_username ? `@${data.ig_username}` : data.ig_account_id}`
      : "Pega tu Token de Meta abajo y pulsa Detectar.";
  }
  $("#set-auto-reply").checked = Boolean(data.auto_reply_enabled);
  $("#set-uncertain-mode").value = data.auto_reply_uncertain_mode || "check_and_confirm";
  $("#set-seller-rules").value = data.seller_rules || "";
  $("#set-negotiation-pct").value = String(data.negotiation_max_pct || 0);
  $("#set-pack-discount").checked = data.pack_discount_enabled !== false;
  $("#set-pack-2-pct").value = String(data.pack_2_pct ?? 10);
  $("#set-pack-3-pct").value = String(data.pack_3_pct ?? 15);
  $("#set-cold-followup").checked = Boolean(data.cold_followup_enabled);
  $("#set-auto-review-msg").checked = data.auto_review_msg_enabled !== false;
  $("#set-weekly-summary").checked = data.weekly_summary_enabled !== false;
  $("#set-auto-republish").checked = Boolean(data.auto_republish_enabled);
  $("#set-republish-days").value = String(data.auto_republish_days || 20);
  $("#set-republish-per-day").value = String(data.auto_republish_per_day || 1);
  $("#set-republish-ai").checked = data.auto_republish_use_ai !== false;
  $("#set-poll-mins").value = String(data.poll_interval_minutes || 0);

  const logCard = $("#autoreply-log-card");
  const logs = data.auto_reply_logs || [];
  if (logs.length) {
    logCard.classList.remove("hidden");
    $("#autoreply-logs").innerHTML = logs
      .map((l) => {
        const badge =
          l.decision === "reply"
            ? "🤖 Respondido"
            : l.decision === "check_and_confirm"
              ? "⚠️ Pendiente confirmar"
              : "🔔 Escalado a ti";
        return `
          <div class="log-row">
            <div><strong>${escapeHtml(badge)}</strong> · ${escapeHtml(l.buyer)} (${escapeHtml(l.item)}) · ${formatTime(l.ts)}</div>
            <div class="muted">Comprador: «${escapeHtml(l.incoming)}»</div>
            ${l.reply_sent ? `<div class="log-reply">Enviado: «${escapeHtml(l.reply_sent)}»</div>` : `<div class="log-warn">${escapeHtml(l.summary || "Sin respuesta automática")}</div>`}
          </div>`;
      })
      .join("");
  } else {
    logCard.classList.add("hidden");
  }

  const haNativeBox = $("#ha-native-push-box");
  if (haNativeBox) {
    if (data.notify_service) {
      haNativeBox.classList.remove("hidden");
      $("#ha-native-push-status").textContent = `✅ Respaldo nativo Home Assistant activo (${data.notify_service}) · despierta el móvil bloqueado.`;
    } else {
      haNativeBox.classList.add("hidden");
    }
  }

  const alexaBox = $("#ha-alexa-box");
  const alexas = data.alexa_services || [];
  if (alexas.length) {
    alexaBox.classList.remove("hidden");
    const selectedSet = new Set(
      Array.isArray(data.selected_alexa_services) && data.selected_alexa_services.length
        ? data.selected_alexa_services
        : data.alexa_service
          ? [data.alexa_service]
          : []
    );
    $("#set-alexa-services-list").innerHTML = alexas
      .map((s) => {
        const label = s.replace("notify.alexa_media_", "").replace(/_/g, " ");
        const checked = selectedSet.has(s) ? " checked" : "";
        return `<label class="checkbox-field inline-check"><input type="checkbox" class="alexa-svc-chk" value="${escapeHtml(s)}"${checked} /><span>🗣️ ${escapeHtml(label)}</span></label>`;
      })
      .join("");
    $("#set-alexa-mode").value = data.alexa_mode || "sales_only";
    $("#set-alexa-start").value = String(data.alexa_start_hour ?? 9);
    $("#set-alexa-end").value = String(data.alexa_end_hour ?? 21);
  } else {
    alexaBox.classList.add("hidden");
  }
}

$("#btn-save-settings").addEventListener("click", async () => {
  const payload = {
    gemini_api_key: $("#set-gemini-key").value.trim(),
    auto_reply_enabled: $("#set-auto-reply").checked,
    auto_reply_uncertain_mode: $("#set-uncertain-mode").value,
    seller_rules: $("#set-seller-rules").value.trim(),
    negotiation_max_pct: Number($("#set-negotiation-pct").value || 0),
    pack_discount_enabled: $("#set-pack-discount").checked,
    pack_2_pct: Number($("#set-pack-2-pct").value || 10),
    pack_3_pct: Number($("#set-pack-3-pct").value || 15),
    cold_followup_enabled: $("#set-cold-followup").checked,
    auto_review_msg_enabled: $("#set-auto-review-msg").checked,
    weekly_summary_enabled: $("#set-weekly-summary").checked,
    auto_republish_enabled: $("#set-auto-republish").checked,
    auto_republish_days: Number($("#set-republish-days").value || 20),
    auto_republish_per_day: Number($("#set-republish-per-day").value || 1),
    auto_republish_use_ai: $("#set-republish-ai").checked,
    ai_budget_eur: Number($("#set-ai-budget")?.value || 5),
    ig_access_token: $("#set-ig-token")?.value.trim() || "",
    ig_account_id: $("#set-ig-account-id")?.value.trim() || "",
    poll_interval_minutes: Number($("#set-poll-mins").value || 0),
  };
  if (!$("#ha-alexa-box").classList.contains("hidden")) {
    payload.selected_alexa_services = $$(".alexa-svc-chk:checked").map((c) => c.value);
    payload.alexa_mode = $("#set-alexa-mode").value;
    payload.alexa_start_hour = Number($("#set-alexa-start").value || 9);
    payload.alexa_end_hour = Number($("#set-alexa-end").value || 21);
  }
  const data = await api("settings", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (data.ok) {
    showToast("Ajustes de IA, auto-piloto y avisos guardados ✓");
    loadStatus();
    loadSettings();
  } else {
    showToast(data.error || "Error guardando ajustes");
  }
});

$("#btn-run-autoreply").addEventListener("click", async () => {
  const btn = $("#btn-run-autoreply");
  btn.disabled = true;
  btn.textContent = "Comprobando...";
  try {
    const data = await api("autoreply/run", { method: "POST" });
    if (data.ok) {
      if (data.seeded) {
        showToast("Memoria inicializada con tus chats actuales ✓ (solo responderá a mensajes nuevos)", 4000);
      } else {
        const n = (data.actions || []).length;
        showToast(n ? `Auto-piloto procesó ${n} mensaje(s) nuevo(s) ✓` : "Sin mensajes nuevos pendientes ✓");
      }
      loadSettings();
    } else {
      showToast(data.error || "Error comprobando chats");
    }
  } finally {
    btn.disabled = false;
    btn.textContent = "⚡ Comprobar chats nuevos ahora";
  }
});

$("#btn-test-weekly").addEventListener("click", async () => {
  const data = await api("weekly-summary/test", { method: "POST" });
  showToast(data.ok ? `Resumen enviado: ${data.body}` : "Error enviando resumen", 4500);
});

$("#btn-reset-ai-usage").addEventListener("click", async () => {
  if (!confirm("¿Reiniciar el contador de consumo IA de este mes a 0?")) return;
  const data = await api("ai/usage/reset", { method: "POST" });
  if (data.ok && data.ai_usage) {
    renderAiUsage(data.ai_usage);
    showToast("Contador IA reiniciado ✓");
  }
});

$("#btn-detect-ig").addEventListener("click", async () => {
  const btn = $("#btn-detect-ig");
  btn.disabled = true;
  btn.textContent = "🔍 Buscando cuenta profesional...";
  try {
    const data = await api("instagram/detect", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ access_token: $("#set-ig-token").value.trim() }),
    });
    if (data.ok && data.account) {
      $("#set-ig-account-id").value = data.account.ig_account_id || "";
      $("#ig-conn-status").textContent = `✅ Conectado: @${data.account.username || data.account.ig_account_id} (${data.account.page_name || "Meta"})`;
      showToast(`¡Instagram @${data.account.username || "conectado"} listo para publicar! 🚀`, 4500);
    } else {
      showToast(data.error || "No se pudo detectar la cuenta de Instagram", 5500);
    }
  } finally {
    btn.disabled = false;
    btn.textContent = "🔍 Detectar y conectar mi cuenta de Instagram";
  }
});

$("#btn-run-republish-now").addEventListener("click", async () => {
  if (!confirm("¿Resubir ahora tu anuncio activo más antiguo que supere los días configurados?")) return;
  const btn = $("#btn-run-republish-now");
  btn.disabled = true;
  btn.textContent = "🚀 Resubiendo...";
  try {
    const data = await api("republish/run", { method: "POST" });
    showToast(data.message || data.error || "Completado", 4500);
    if (data.ok) {
      state.items = [];
      loadSettings();
    }
  } finally {
    btn.disabled = false;
    btn.textContent = "🚀 Resubir ahora el anuncio más antiguo";
  }
});

$("#btn-test-alexa").addEventListener("click", async () => {
  const data = await api("alexa/test", { method: "POST" });
  showToast(data.ok ? "Aviso de voz enviado a Alexa 🗣️" : (data.message || "Guarda primero un altavoz Alexa"), 3800);
});

function syncAppBadge(n) {
  if ("setAppBadge" in navigator) {
    if (n > 0) navigator.setAppBadge(n).catch(() => {});
    else if ("clearAppBadge" in navigator) navigator.clearAppBadge().catch(() => {});
  }
}

function updateBadge(n) {
  const count = Math.max(0, Number(n || 0));
  const b = $("#unread-badge");
  if (count > 0) {
    b.textContent = count;
    b.classList.remove("hidden");
  } else {
    b.classList.add("hidden");
  }
  if (state.loggedIn) {
    const pill = $("#status-pill");
    if (pill) pill.textContent = `Conectado · ${count} sin leer`;
  }
  syncAppBadge(count);
}

function recalcUnreadBadge() {
  const total = state.conversations.reduce((acc, c) => acc + (c.unread || 0), 0);
  updateBadge(total);
}

// --- Inbox ---
async function loadInbox() {
  const list = $("#chats-list");
  list.innerHTML = `<div class="empty">Cargando chats...</div>`;
  const data = await api("inbox");
  if (!data.ok) {
    list.innerHTML = `<div class="empty">${escapeHtml(data.error || "Error cargando chats")}</div>`;
    return;
  }
  state.conversations = data.conversations || [];
  updateBadge(data.unread_total || 0);
  renderInbox();
}

function renderMsgTick(status) {
  const st = String(status || "").toLowerCase();
  if (st === "read" || st === "seen") {
    return `<span class="msg-tick read" title="Leído">✓✓</span>`;
  }
  if (st === "received" || st === "delivered") {
    return `<span class="msg-tick" title="Entregado">✓✓</span>`;
  }
  return `<span class="msg-tick" title="Enviado">✓</span>`;
}

function formatMsgHour(ts) {
  if (!ts) return "";
  return new Date(ts).toLocaleTimeString("es-ES", { hour: "2-digit", minute: "2-digit" });
}

function renderInbox() {
  const q = ($("#chat-search").value || "").toLowerCase().trim();
  const list = $("#chats-list");
  const threeDaysMs = 3 * 86400 * 1000;
  const filtered = state.conversations.filter((c) => {
    if (state.chatFilter === "unread" && !(c.unread > 0)) return false;
    if (state.chatFilter === "hot" && !c.hot_lead) return false;
    if (state.chatFilter === "need_reply" && c.last_message.from_self) return false;
    if (state.chatFilter === "waiting" && !c.last_message.from_self) return false;
    if (state.chatFilter === "cold") {
      const age = Date.now() - (c.last_message.timestamp || 0);
      if (c.dismissed_cold || !c.item.is_mine || c.item.status !== "published" || !c.last_message.from_self || age < threeDaysMs) {
        return false;
      }
    }
    if (q) {
      const hay = `${c.item.title || ""} ${c.with_user.name || ""}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });
  if (!filtered.length) {
    list.innerHTML = `<div class="empty">No hay conversaciones con ese filtro</div>`;
    return;
  }
  list.innerHTML = filtered
    .map((c) => {
      const rVal = c.with_user.rating;
      const ratingHtml =
        typeof rVal === "number" && rVal > 0
          ? `<span class="rating-pill">⭐ ${rVal.toFixed(1)}</span>`
          : `<span class="rating-pill warn">⚠️ 0★</span>`;
      const hotHtml = c.hot_lead ? `<span class="hot-badge" title="Comprador con alta intención">🔥</span>` : "";
      const aiMuteHtml = c.ai_muted
        ? c.ai_mute_reason === "discarded"
          ? `<span class="rating-pill warn" title="Chat descartado · IA y seguimiento pausados">🚫 Descartado</span>`
          : c.ai_mute_reason === "whatsapp"
          ? `<span class="rating-pill" title="Llevado a WhatsApp · IA y seguimiento pausados">📱 WA</span>`
          : `<span class="rating-pill warn" title="IA y seguimiento pausados en este chat">🔕 IA off</span>`
        : "";
      const profBadge =
        state.profiles.length > 1 && c.profile_name
          ? `<span class="profile-pill" style="background:${escapeHtml(c.profile_color || "#13c1ac")}">${escapeHtml(c.profile_name)}</span>`
          : "";
      return `
      <div class="chat-row ${!c.last_message.from_self ? "needs-reply" : ""}" data-id="${escapeHtml(c.id)}">
        <img class="chat-thumb" src="${escapeHtml(c.item.image_url || "./static/icon.svg")}" alt="" />
        <div class="chat-meta">
          <div class="chat-top">
            <span class="chat-user">${profBadge}${hotHtml}${escapeHtml(c.with_user.name)}${ratingHtml}${aiMuteHtml}</span>
            <span class="chat-time">${formatTime(c.last_message.timestamp)}</span>
          </div>
          <div class="chat-item-title">${escapeHtml(c.item.title)} · ${c.item.price ?? ""}€</div>
          <div class="chat-last">${c.last_message.from_self ? `${renderMsgTick(c.last_message.status)} Tú: ` : ""}${escapeHtml(c.last_message.text)}</div>
        </div>
        ${state.chatFilter === "cold" ? `<button type="button" class="btn-dismiss-cold" data-dismiss-cold="${escapeHtml(c.id)}" title="Quitar de fríos">✕ Quitar</button>` : ""}
        ${c.unread > 0 ? `<span class="unread-dot">${c.unread}</span>` : ""}
      </div>`;
    })
    .join("");
  $$(".btn-dismiss-cold").forEach((btn) =>
    btn.addEventListener("click", async (e) => {
      e.stopPropagation();
      const cid = btn.dataset.dismissCold;
      await api(`chats/${encodeURIComponent(cid)}/dismiss-cold`, { method: "POST" });
      const target = state.conversations.find((x) => x.id === cid);
      if (target) target.dismissed_cold = true;
      showToast("Quitado de clientes fríos ✓");
      renderInbox();
    })
  );
  $$(".chat-row").forEach((row) =>
    row.addEventListener("click", () => openChat(row.dataset.id))
  );
}

$("#chat-search").addEventListener("input", renderInbox);
$$("#chat-filters .pill").forEach((p) =>
  p.addEventListener("click", () => {
    $$("#chat-filters .pill").forEach((x) => x.classList.remove("active"));
    p.classList.add("active");
    state.chatFilter = p.dataset.filter;
    renderInbox();
  })
);

async function openChatById(convId) {
  if (!convId || !state.loggedIn) return;
  switchTab("chats");
  await loadInbox();
  const found = state.conversations.find((c) => c.id === convId);
  if (found) {
    openChat(convId);
  }
}

function updateChatAiMuteUI(muted, reason) {
  const btnMute = $("#btn-chat-ai-mute");
  const btnDiscard = $("#btn-chat-discard");
  if (btnMute) {
    btnMute.textContent = muted ? "🔕" : "🤖";
    btnMute.style.opacity = muted ? "1" : "0.9";
    btnMute.style.borderColor = muted ? "#f59e0b" : "";
    btnMute.title = muted
      ? `IA y seguimiento pausados (${reason || "manual"}). Toca para reactivar.`
      : "IA activa en este chat. Toca para pausar IA y seguimiento automático.";
  }
  if (btnDiscard) {
    const isDisc = Boolean(muted && reason === "discarded");
    btnDiscard.style.borderColor = isDisc ? "#ef4444" : "";
    btnDiscard.style.opacity = isDisc ? "1" : "0.85";
    btnDiscard.title = isDisc
      ? "Chat marcado como descartado (IA y seguimiento 24h pausados)"
      : "Descartar encargo (pausa IA y seguimiento 24h en este chat)";
  }
}

async function setActiveChatAiMute(muted, reason) {
  const conv = state.activeConv;
  if (!conv) return;
  const res = await api(`conversations/${encodeURIComponent(conv.id)}/ai-mute`, {
    method: "POST",
    body: JSON.stringify({ muted, reason }),
  });
  if (!res.ok) {
    showToast(res.error || "No se pudo actualizar el estado de IA");
    return;
  }
  conv.ai_muted = Boolean(res.ai_muted);
  conv.ai_mute_reason = res.ai_mute_reason || "";
  if (conv.ai_muted && conv.ai_mute_reason === "discarded") {
    conv.dismissed_cold = true;
  }
  updateChatAiMuteUI(conv.ai_muted, conv.ai_mute_reason);
  renderInbox();
  if (!conv.ai_muted) {
    showToast("🤖 IA y seguimiento reactivados en este chat");
  } else if (conv.ai_mute_reason === "discarded") {
    showToast("🚫 Chat descartado: IA y seguimiento 24h pausados");
  } else {
    showToast("🔕 IA y seguimiento pausados en este chat");
  }
}

$("#btn-chat-ai-mute")?.addEventListener("click", () => {
  const conv = state.activeConv;
  if (!conv) return;
  const nextMuted = !conv.ai_muted;
  setActiveChatAiMute(nextMuted, nextMuted ? "manual" : "unmuted");
});

$("#btn-chat-discard")?.addEventListener("click", () => {
  const conv = state.activeConv;
  if (!conv) return;
  setActiveChatAiMute(true, "discarded");
});

async function openChat(convId) {
  const conv = state.conversations.find((c) => c.id === convId);
  if (!conv) return;
  state.activeConv = conv;
  if (conv.unread > 0) {
    conv.unread = 0;
    recalcUnreadBadge();
    renderInbox();
  }
  $("#chat-modal-user").textContent = state.profiles.length > 1 && conv.profile_name ? `${conv.with_user.name} · [${conv.profile_name}]` : conv.with_user.name;
  $("#chat-modal-item").textContent = `${conv.item.title} (${conv.item.price ?? ""}€)`;
  updateChatAiMuteUI(Boolean(conv.ai_muted), conv.ai_mute_reason || "");
  $("#chat-messages").innerHTML = `<div class="empty">Cargando mensajes...</div>`;
  openModal("chat-modal");

  const pidQ = conv.profile_id ? `?profile_id=${encodeURIComponent(conv.profile_id)}` : "";
  const [data] = await Promise.all([
    api(`conversations/${encodeURIComponent(convId)}${pidQ}`),
    state.salesOngoing.length ? Promise.resolve() : loadDashSales(),
  ]);
  if (!data.ok) {
    $("#chat-messages").innerHTML = `<div class="empty">${escapeHtml(data.error || "Error")}</div>`;
    return;
  }
  if (typeof data.ai_muted === "boolean") {
    conv.ai_muted = data.ai_muted;
    conv.ai_mute_reason = data.ai_mute_reason || "";
    updateChatAiMuteUI(conv.ai_muted, conv.ai_mute_reason);
    renderInbox();
  }
  state.activeMessages = data.messages || [];
  const draftBox = $("#chat-ai-draft-box");
  if (draftBox) {
    if (data.ai_draft && data.ai_draft.text) {
      $("#chat-ai-draft-text").textContent = data.ai_draft.text;
      draftBox.classList.remove("hidden");
    } else {
      draftBox.classList.add("hidden");
      $("#chat-ai-draft-text").textContent = "";
    }
  }
  renderMessages();
}

$("#btn-use-ai-draft")?.addEventListener("click", () => {
  const txt = $("#chat-ai-draft-text")?.textContent?.trim() || "";
  if (txt) {
    $("#reply-input").value = txt;
    $("#reply-input").focus();
  }
  $("#chat-ai-draft-box")?.classList.add("hidden");
});

$("#btn-send-ai-draft")?.addEventListener("click", async () => {
  const txt = $("#chat-ai-draft-text")?.textContent?.trim() || "";
  if (!txt || !state.activeConv) return;
  $("#reply-input").value = txt;
  $("#chat-ai-draft-box")?.classList.add("hidden");
  $("#reply-form").dispatchEvent(new Event("submit", { cancelable: true, bubbles: true }));
});

function renderMessages() {
  const box = $("#chat-messages");
  const seenIds = new Set();
  const deduped = [];
  for (const m of state.activeMessages) {
    if (m.id && seenIds.has(m.id)) continue;
    if (m.id) seenIds.add(m.id);
    const prev = deduped[deduped.length - 1];
    if (
      prev &&
      prev.from_self === m.from_self &&
      prev.text === m.text &&
      Math.abs((m.timestamp || 0) - (prev.timestamp || 0)) < 5000
    ) {
      continue;
    }
    deduped.push(m);
  }
  box.innerHTML = deduped
    .map((m) => {
      const cls = m.type !== "text" ? "sys" : m.from_self ? "me" : "them";
      const isIncomingOffer =
        m.offer_id &&
        /ha hecho una (oferta|contraoferta)/i.test(m.text || "") &&
        !/^Has hecho/i.test(m.text || "");
      const offerBtns = isIncomingOffer
        ? `<div class="offer-actions">
             <button type="button" class="btn btn-primary" data-offer-accept="${escapeHtml(m.offer_id)}">✅ Aceptar</button>
             <button type="button" class="btn btn-secondary" data-offer-counter="${escapeHtml(m.offer_id)}">💶 Contraofertar</button>
             <button type="button" class="btn btn-danger" data-offer-decline="${escapeHtml(m.offer_id)}">❌ Rechazar</button>
           </div>`
        : "";
      const isSaleMsg =
        m.type !== "text" &&
        /has hecho una venta|selecciona un m[eé]todo de env[ií]o|entrega el paquete|prepara el paquete/i.test(m.text || "");
      let saleBtn = "";
      if (isSaleMsg && state.activeConv) {
        const matchedSale = findSaleForConv(state.activeConv);
        if (matchedSale) {
          const needsAccept = (matchedSale.tracking_url || "").includes("/selling/accept") || /selecciona un m[eé]todo/i.test(matchedSale.detail || m.text || "");
          saleBtn = `<div class="offer-actions">
            <button type="button" class="btn btn-primary" data-chat-sale="${escapeHtml(matchedSale.request_id || matchedSale.id || "")}">${needsAccept ? "✅ Aceptar venta / Elegir envío" : "🏷️ Ver Etiqueta / Envío"}</button>
          </div>`;
        }
      }
      const metaHtml = m.type === "text"
        ? `<div class="bubble-meta"><span>${formatMsgHour(m.timestamp)}</span>${m.from_self ? renderMsgTick(m.status) : ""}</div>`
        : "";
      return `<div class="bubble ${cls}">${escapeHtml(m.text)}${offerBtns}${saleBtn}${metaHtml}</div>`;
    })
    .join("");
  $$("[data-chat-sale]").forEach((b) =>
    b.addEventListener("click", () => {
      const rid = b.dataset.chatSale;
      const tx = state.salesOngoing.find((s) => String(s.request_id || s.id) === String(rid));
      if (tx) openSaleLabelModal(tx);
    })
  );
  $$("[data-offer-accept]").forEach((b) =>
    b.addEventListener("click", () => handleOfferAction(b.dataset.offerAccept, "accept"))
  );
  $$("[data-offer-decline]").forEach((b) =>
    b.addEventListener("click", () => handleOfferAction(b.dataset.offerDecline, "decline"))
  );
  $$("[data-offer-counter]").forEach((b) =>
    b.addEventListener("click", () => handleOfferCounter(b.dataset.offerCounter))
  );
  box.scrollTop = box.scrollHeight;
}

async function handleOfferAction(offerId, action) {
  const label = action === "accept" ? "aceptar" : "rechazar";
  if (!confirm(`¿Seguro que quieres ${label} esta oferta?`)) return;
  const data = await api(`offers/${encodeURIComponent(offerId)}/respond`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ action, profile_id: state.activeConv?.profile_id || "primary" }),
  });
  if (data.ok) {
    showToast(action === "accept" ? "Oferta aceptada ✅" : "Oferta rechazada");
    if (state.activeConv) openChat(state.activeConv.id);
  } else {
    showToast(data.error || "No se pudo responder a la oferta (puede haber caducado)", 4000);
  }
}

async function handleOfferCounter(offerId) {
  const val = prompt("¿Qué contraoferta (€) quieres enviar?");
  if (!val || isNaN(Number(val))) return;
  const data = await api(`offers/${encodeURIComponent(offerId)}/counter`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ amount: Number(val), profile_id: state.activeConv?.profile_id || "primary" }),
  });
  if (data.ok) {
    showToast(`Contraoferta de ${val} € enviada ✓`);
    if (state.activeConv) openChat(state.activeConv.id);
  } else {
    showToast(data.error || "No se pudo enviar la contraoferta", 4000);
  }
}

$("#btn-chat-to-order").addEventListener("click", async () => {
  if (!state.activeConv) return;
  const btn = $("#btn-chat-to-order");
  btn.disabled = true;
  showToast("Extrayendo datos del pedido con IA...");
  try {
    const data = await api("ai/extract-order", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        item_title: state.activeConv.item.title,
        item_price: state.activeConv.item.price,
        buyer_name: state.activeConv.with_user.name,
        messages: state.activeMessages,
      }),
    });
    const r = (data.ok && data.result) || {
      title: state.activeConv.item.title,
      client: state.activeConv.with_user.name,
      price: state.activeConv.item.price || 0,
      notes: "",
    };
    closeModal("chat-modal");
    switchTab("dashboard");
    openOrderModal(null);
    $("#ord-title").value = r.title || state.activeConv.item.title || "";
    $("#ord-client").value = r.client || state.activeConv.with_user.name || "";
    $("#ord-price").value = r.price ?? state.activeConv.item.price ?? "";
    $("#ord-notes").value = r.notes || "";
    updateOrderLiveCalc();
  } finally {
    btn.disabled = false;
  }
});

$("#chat-back").addEventListener("click", () => closeModal("chat-modal"));

$$(".quick-replies .chip[data-text]").forEach((chip) => {
  chip.addEventListener("click", () => {
    $("#reply-input").value = chip.dataset.text;
    $("#reply-input").focus();
  });
});

$$(".quick-replies .chip[data-ai-tone]").forEach((chip) => {
  chip.addEventListener("click", async () => {
    if (!state.activeConv) return;
    const orig = chip.textContent;
    chip.disabled = true;
    chip.textContent = "Pensando...";
    try {
      const data = await api(`conversations/${encodeURIComponent(state.activeConv.id)}/ai-suggest`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          item_title: state.activeConv.item.title,
          item_price: state.activeConv.item.price,
          buyer_name: state.activeConv.with_user.name,
          tone: chip.dataset.aiTone,
          messages: state.activeMessages,
        }),
      });
      if (data.ok && data.suggestion) {
        $("#reply-input").value = data.suggestion;
        $("#reply-input").focus();
        if (data.mode === "template") {
          showToast("Plantilla rápida lista (pon tu clave Gemini en Ajustes para IA personalizada)", 3500);
        }
      } else {
        showToast(data.error || "No se pudo generar sugerencia");
      }
    } finally {
      chip.disabled = false;
      chip.textContent = orig;
    }
  });
});

$("#reply-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  if (!state.activeConv || state.sendingReply) return;
  const input = $("#reply-input");
  const sendBtn = $("#btn-send-reply");
  const text = input.value.trim();
  if (!text) return;
  state.sendingReply = true;
  input.disabled = true;
  sendBtn.disabled = true;
  try {
    const data = await api(`conversations/${encodeURIComponent(state.activeConv.id)}/reply`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message: text, profile_id: state.activeConv.profile_id || "primary" }),
    });
    if (data.ok) {
      state.activeMessages.push({
        id: `local-${Date.now()}`,
        text,
        from_self: true,
        type: "text",
        status: "sent",
        timestamp: Date.now(),
      });
      state.activeConv.unread = 0;
      state.activeConv.last_message = {
        ...state.activeConv.last_message,
        text,
        from_self: true,
        status: "sent",
        timestamp: Date.now(),
      };
      recalcUnreadBadge();
      renderInbox();
      renderMessages();
      input.value = "";
      showToast("Mensaje enviado ✓");
    } else {
      showToast(data.error || "Error enviando mensaje");
    }
  } finally {
    state.sendingReply = false;
    input.disabled = false;
    sendBtn.disabled = false;
    input.focus();
  }
});

// --- Bulk Follow-Up ---
$("#btn-open-bulk").addEventListener("click", () => {
  const mineConvs = state.conversations.filter((c) => c.item.is_mine && c.item.status === "published");
  const byItem = new Map();
  mineConvs.forEach((c) => {
    if (!byItem.has(c.item.id)) byItem.set(c.item.id, c.item.title);
  });
  const sel = $("#bulk-item-select");
  sel.innerHTML = `<option value="">Todos los artículos publicados (${mineConvs.length} chats)</option>` +
    Array.from(byItem.entries())
      .map(([id, title]) => `<option value="${escapeHtml(id)}">${escapeHtml(title)}</option>`)
      .join("");
  renderBulkTargets();
  openModal("bulk-modal");
});

function renderBulkTargets() {
  const itemId = $("#bulk-item-select").value;
  const list = state.conversations.filter(
    (c) => c.item.is_mine && c.item.status === "published" && (!itemId || c.item.id === itemId)
  );
  const box = $("#bulk-targets");
  if (!list.length) {
    box.innerHTML = `<div class="empty">No hay chats activos para este filtro</div>`;
    return;
  }
  box.innerHTML = list
    .map(
      (c) => `
      <label class="bulk-item">
        <input type="checkbox" class="bulk-check" value="${escapeHtml(c.id)}" ${itemId ? "checked" : ""} />
        <div class="bulk-item-info">
          <div class="bulk-item-name">${escapeHtml(c.with_user.name)} · ${escapeHtml(c.item.title)}</div>
          <div class="bulk-item-sub">${c.last_message.from_self ? "Tú: " : ""}${escapeHtml(c.last_message.text)}</div>
        </div>
      </label>`
    )
    .join("");
}

$("#bulk-item-select").addEventListener("change", renderBulkTargets);
$("#bulk-back").addEventListener("click", () => closeModal("bulk-modal"));

$("#btn-bulk-select-cold").addEventListener("click", () => {
  const threeDaysMs = 3 * 86400 * 1000;
  let count = 0;
  $$(".bulk-check").forEach((chk) => {
    const conv = state.conversations.find((c) => c.id === chk.value);
    const isCold =
      conv &&
      !conv.dismissed_cold &&
      conv.last_message.from_self &&
      Date.now() - (conv.last_message.timestamp || 0) >= threeDaysMs;
    chk.checked = Boolean(isCold);
    if (isCold) count++;
  });
  showToast(count ? `${count} chats fríos (>3 días) marcados ❄️` : "No hay chats fríos (>3 días) aquí");
});

$("#btn-send-bulk").addEventListener("click", async () => {
  const ids = $$(".bulk-check:checked").map((x) => x.value);
  const message = $("#bulk-message").value.trim();
  if (!ids.length) return showToast("Selecciona al menos un chat");
  if (!message) return showToast("Escribe el mensaje");
  if (!confirm(`¿Enviar este mensaje a ${ids.length} chats?`)) return;

  const btn = $("#btn-send-bulk");
  btn.disabled = true;
  btn.textContent = "Enviando...";
  try {
    const data = await api("inbox/bulk-reply", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ conversation_ids: ids, message }),
    });
    if (data.ok) {
      showToast(`Enviado a ${data.sent} chats ✓`);
      $("#bulk-modal").classList.add("hidden");
      loadInbox();
    } else {
      showToast(data.error || "No se pudo enviar");
    }
  } finally {
    btn.disabled = false;
    btn.textContent = "Enviar a los seleccionados";
  }
});

// --- My Items ---
async function loadItems(opts = {}) {
  const silent = Boolean(opts.silent);
  const force = Boolean(opts.force);
  const box = $("#items-list");
  if (!silent && !state.items.length) {
    box.innerHTML = `<div class="empty">Cargando anuncios...</div>`;
  }
  const data = await api(force ? "items?force=1" : "items");
  if (!data.ok) {
    if (!silent) box.innerHTML = `<div class="empty">${escapeHtml(data.error || "Error cargando anuncios")}</div>`;
    return;
  }
  state.items = data.items || [];
  state.stats = data.stats || null;
  state.republishDays = data.republish_days || 20;
  if (state.stats) {
    $("#st-total").textContent = state.stats.total;
    $("#st-active").textContent = state.stats.active;
    $("#st-reserved").textContent = state.stats.reserved;
    $("#st-value").textContent = `${Math.round(state.stats.total_value)} €`;
    $("#items-stats").classList.remove("hidden");
    const pillStale = $("#pill-stale");
    if (pillStale) {
      const sc = state.stats.stale || 0;
      pillStale.textContent = `🚀 Resubir (>${state.republishDays}d)${sc ? ` · ${sc}` : ""}`;
    }
    const pillDiag = $("#pill-diag");
    if (pillDiag) {
      const dc = state.stats.diag_count || 0;
      pillDiag.textContent = `🩺 Diagnóstico${dc ? ` · ${dc}` : ""}`;
    }
  }
  renderItems();
  if (data.metrics_pending && !silent) {
    clearTimeout(loadItems._t);
    loadItems._t = setTimeout(() => loadItems({ silent: true }), 4000);
  }
}

const DIAG_LABELS = {
  hot_favs: "❤️ Muchos favs · baja 1 €",
  low_seo: "🔍 Pocas visitas · mejora SEO",
  low_conv: "📷 Pocos favs · revisa foto/precio",
  stale: "⏳ Estancado · resubir arriba",
};

function formatItemDate(it) {
  if (!it.created_at_ms) return "";
  const d = new Date(it.created_at_ms).toLocaleDateString("es-ES", { day: "numeric", month: "short" });
  return it.age_days != null ? `📅 ${d} (${it.age_days}d)` : `📅 ${d}`;
}

function renderItems() {
  const q = ($("#item-search").value || "").toLowerCase().trim();
  const sort = $("#item-sort").value;
  const box = $("#items-list");
  let filtered = state.items.filter((it) => {
    if (state.itemFilter === "active" && (it.sold || it.reserved)) return false;
    if (state.itemFilter === "diag") {
      if (it.sold || it.reserved || !it.diag || it.diag === "star") return false;
    }
    if (state.itemFilter === "stale") {
      if (it.sold || it.reserved || it.age_days == null || it.age_days < state.republishDays) return false;
    }
    if (state.itemFilter === "reserved" && (!it.reserved || it.sold)) return false;
    if (state.itemFilter === "sold" && !it.sold) return false;
    if (q && !(it.title || "").toLowerCase().includes(q)) return false;
    return true;
  });
  if (state.itemFilter === "stale" && sort === "default") {
    filtered = [...filtered].sort((a, b) => (b.age_days || 0) - (a.age_days || 0));
  }
  if (state.itemFilter === "diag" && sort === "default") {
    filtered = [...filtered].sort((a, b) => (b.favorites || 0) - (a.favorites || 0));
  }
  if (sort === "price_desc") filtered = [...filtered].sort((a, b) => b.price - a.price);
  if (sort === "price_asc") filtered = [...filtered].sort((a, b) => a.price - b.price);
  if (sort === "title") filtered = [...filtered].sort((a, b) => (a.title || "").localeCompare(b.title || ""));

  if (!filtered.length) {
    box.innerHTML = `<div class="empty">${
      state.itemFilter === "stale"
        ? `¡Genial! No tienes anuncios activos con más de ${state.republishDays} días`
        : state.itemFilter === "diag"
          ? "¡Todo tus anuncios activos están rindiendo genial! 🌟"
          : "No hay anuncios con ese filtro"
    }</div>`;
    return;
  }
  box.innerHTML = filtered
    .map((it) => {
      const isStale = !it.sold && !it.reserved && it.age_days != null && it.age_days >= state.republishDays;
      const tagHtml = it.sold
        ? `<span class="item-tag sold">Vendido</span>`
        : it.reserved
          ? `<span class="item-tag reserved">Reservado</span>`
          : isStale
            ? `<span class="item-tag stale">Hace ${it.age_days}d</span>`
            : "";
      const dateTxt = formatItemDate(it);
      const statsTxt = `👁️ ${it.views || 0} · ❤️ ${it.favorites || 0}`;
      const diagHtml =
        state.itemFilter === "diag" && DIAG_LABELS[it.diag]
          ? `<span class="diag-badge diag-${escapeHtml(it.diag)}">${DIAG_LABELS[it.diag]}</span>`
          : "";
      const actionBtns =
        state.itemFilter === "stale"
          ? `<div class="item-repub-actions">
               <button type="button" class="btn btn-secondary" data-repub-id="${escapeHtml(it.id)}" data-repub-ai="0">🚀 Resubir</button>
               <button type="button" class="btn btn-ai" data-repub-id="${escapeHtml(it.id)}" data-repub-ai="1">✨ + IA</button>
             </div>`
          : state.itemFilter === "diag"
            ? `<div class="item-repub-actions">
                 <button type="button" class="btn btn-secondary" data-drop-id="${escapeHtml(it.id)}">-1 € ❤️</button>
                 <button type="button" class="btn btn-ai" data-repub-id="${escapeHtml(it.id)}" data-repub-ai="1">✨ SEO</button>
               </div>`
            : "";
      return `
      <div class="item-card" data-id="${escapeHtml(it.id)}">
        <div class="item-img-wrap">
          <img class="item-img" src="${escapeHtml(it.image_url || "./static/icon.svg")}" alt="" />
          ${tagHtml}
        </div>
        <div class="item-body">
          <div class="item-price">${it.price ?? 0} €</div>
          <div class="item-title">${escapeHtml(it.title)}</div>
          ${diagHtml}
          <div class="item-meta-row">
            <span>${dateTxt}</span>
            <span>${statsTxt}</span>
          </div>
          ${it.url ? `<a class="item-view-btn" href="${escapeHtml(it.url)}" target="_blank" rel="noopener" onclick="event.stopPropagation()">🔗 Ver publicado ↗</a>` : ""}
          ${actionBtns}
        </div>
      </div>`;
    })
    .join("");
  $$("[data-repub-id]").forEach((btn) =>
    btn.addEventListener("click", async (e) => {
      e.stopPropagation();
      const useAi = btn.dataset.repubAi === "1";
      await triggerRepublish(btn.dataset.repubId, useAi, btn);
    })
  );
  $$("[data-drop-id]").forEach((btn) =>
    btn.addEventListener("click", async (e) => {
      e.stopPropagation();
      const id = btn.dataset.dropId;
      if (!confirm("¿Bajar 1 € este anuncio para avisar a quienes lo tienen en favoritos?")) return;
      btn.disabled = true;
      btn.textContent = "Bajando...";
      const res = await api(`items/${encodeURIComponent(id)}/drop-price`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ delta: 1 }),
      });
      if (res.ok) {
        showToast(res.message || "Precio bajado 1 € ✓", 4000);
        loadItems();
      } else {
        showToast(res.error || "No se pudo bajar el precio", 4000);
        btn.disabled = false;
        btn.textContent = "-1 € ❤️";
      }
    })
  );
  $$(".item-card").forEach((card) =>
    card.addEventListener("click", () => openEditItem(card.dataset.id))
  );
}

$("#item-search").addEventListener("input", renderItems);
$("#item-sort").addEventListener("change", renderItems);
$$("#item-filters .pill").forEach((p) =>
  p.addEventListener("click", () => {
    $$("#item-filters .pill").forEach((x) => x.classList.remove("active"));
    p.classList.add("active");
    state.itemFilter = p.dataset.filter;
    renderItems();
  })
);

function openEditItem(itemId) {
  const it = state.items.find((x) => String(x.id) === String(itemId));
  if (!it) return;
  state.activeItem = it;
  $("#edit-id").value = it.id;
  $("#edit-title").value = it.title || "";
  $("#edit-price").value = it.price ?? "";
  $("#edit-description").value = it.description || "";
  $("#btn-act-reserve").textContent = it.reserved ? "Quitar reserva" : "Reservar";
  $("#btn-act-sold").textContent = it.sold ? "Quitar vendido" : "Marcar vendido";
  const ext = $("#edit-ext-link");
  const viewLive = $("#edit-view-live");
  if (it.url) {
    ext.href = it.url;
    ext.classList.remove("hidden");
    if (viewLive) {
      viewLive.href = it.url;
      viewLive.classList.remove("hidden");
    }
  } else {
    ext.classList.add("hidden");
    if (viewLive) viewLive.classList.add("hidden");
  }
  const mBox = $("#edit-market-box");
  if (mBox) {
    mBox.classList.add("hidden");
    mBox.innerHTML = "";
  }
  state.editPhotos = it.image_url ? [{ id: "", url: it.image_url, big_url: it.image_url }] : [];
  renderEditPhotos();
  openModal("edit-modal");
  loadEditPhotos(it.id);
}

async function loadEditPhotos(itemId) {
  const data = await api(`items/${encodeURIComponent(itemId)}/photos`);
  if (data.ok && Array.isArray(data.photos)) {
    state.editPhotos = data.photos;
    renderEditPhotos();
  }
}

async function saveEditPhotosOrder(newArr, toastMsg = "Orden de fotos guardado ✓") {
  if (!state.activeItem) return;
  const nextIds = newArr.map((x) => x.id).filter(Boolean);
  if (!nextIds.length) return;
  showToast("Actualizando fotos en Wallapop...");
  const res = await api(`items/${encodeURIComponent(state.activeItem.id)}/photos`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ picture_ids: nextIds }),
  });
  if (res.ok) {
    state.editPhotos = res.photos || newArr;
    renderEditPhotos();
    showToast(toastMsg);
    loadItems({ silent: true, force: true });
  } else {
    showToast(res.error || "No se pudo actualizar el orden", 4000);
  }
}

function renderEditPhotos() {
  const box = $("#edit-photos-grid");
  if (!box) return;
  if (!state.editPhotos.length) {
    box.innerHTML = `<div class="muted small">Cargando fotos...</div>`;
    return;
  }
  const n = state.editPhotos.length;
  box.innerHTML = state.editPhotos
    .map(
      (p, idx) => `
      <div class="photo-card-item">
        <div class="photo-thumb-wrap ${idx === 0 ? "cover" : ""}" data-ep-star="${idx}" title="${idx === 0 ? "Portada actual" : "Toca para poner de portada"}">
          <img src="${escapeHtml(p.url)}" alt="" />
          ${n > 1 && p.id ? `<button type="button" class="photo-del-btn" data-ep-del="${idx}" title="Quitar foto">✕</button>` : ""}
          <span class="photo-badge">${idx === 0 ? "⭐ #1 Portada" : `#${idx + 1}`}</span>
        </div>
        ${
          n > 1 && p.id
            ? `<div class="photo-order-bar">
                 <button type="button" class="photo-ord-btn" data-ep-move="${idx}" data-dir="-1" ${idx === 0 ? "disabled" : ""} title="Mover izquierda">◀</button>
                 <button type="button" class="photo-ord-btn star" data-ep-star="${idx}" ${idx === 0 ? "disabled" : ""} title="Poner de portada">⭐</button>
                 <button type="button" class="photo-ord-btn" data-ep-move="${idx}" data-dir="1" ${idx === n - 1 ? "disabled" : ""} title="Mover derecha">▶</button>
               </div>`
            : ""
        }
      </div>`
    )
    .join("");
  $$("[data-ep-del]").forEach((btn) =>
    btn.addEventListener("click", async (e) => {
      e.stopPropagation();
      if (!state.activeItem || state.editPhotos.length <= 1) return;
      if (!confirm("¿Quitar esta foto del anuncio en Wallapop?")) return;
      const idx = Number(btn.dataset.epDel);
      await saveEditPhotosOrder(state.editPhotos.filter((_, i) => i !== idx), "Foto eliminada ✓");
    })
  );
  $$("[data-ep-star]").forEach((el) =>
    el.addEventListener("click", async (e) => {
      e.stopPropagation();
      const idx = Number(el.dataset.epStar);
      if (!state.activeItem || idx === 0 || !state.editPhotos[idx]?.id) return;
      const copy = [...state.editPhotos];
      const [picked] = copy.splice(idx, 1);
      copy.unshift(picked);
      await saveEditPhotosOrder(copy, "Portada actualizada ⭐");
    })
  );
  $$("[data-ep-move]").forEach((btn) =>
    btn.addEventListener("click", async (e) => {
      e.stopPropagation();
      const idx = Number(btn.dataset.epMove);
      const dir = Number(btn.dataset.dir);
      const target = idx + dir;
      if (target < 0 || target >= state.editPhotos.length) return;
      const copy = [...state.editPhotos];
      [copy[idx], copy[target]] = [copy[target], copy[idx]];
      await saveEditPhotosOrder(copy, "Orden de fotos actualizado ✓");
    })
  );
}

$("#btn-edit-add-photo").addEventListener("click", () => $("#edit-photo-file").click());

$("#edit-photo-file").addEventListener("change", async () => {
  const file = $("#edit-photo-file").files?.[0];
  if (!file || !state.activeItem) return;
  const btn = $("#btn-edit-add-photo");
  btn.disabled = true;
  btn.textContent = "Subiendo...";
  try {
    const compressed = await compressImageForAI(file, 1400);
    const fd = new FormData();
    fd.append("photo", compressed, "photo.jpg");
    fd.append("set_as_cover", "false");
    const res = await api(`items/${encodeURIComponent(state.activeItem.id)}/photos/upload`, {
      method: "POST",
      body: fd,
    });
    if (res.ok && Array.isArray(res.photos)) {
      state.editPhotos = res.photos;
      renderEditPhotos();
      showToast("Foto añadida al anuncio ✓");
      loadItems({ silent: true, force: true });
    } else {
      showToast(res.error || "No se pudo subir la foto", 4500);
    }
  } finally {
    btn.disabled = false;
    btn.textContent = "+ Añadir foto";
    $("#edit-photo-file").value = "";
  }
});

$$("[data-edit-nb]").forEach((btn) =>
  btn.addEventListener("click", async () => {
    if (!state.activeItem) return;
    const style = btn.dataset.editNb;
    const orig = btn.textContent;
    $$("[data-edit-nb]").forEach((b) => (b.disabled = true));
    btn.textContent = "🍌 Creando...";
    try {
      const coverUrl = state.editPhotos[0]?.big_url || state.activeItem.image_url || "";
      const res = await api(`items/${encodeURIComponent(state.activeItem.id)}/photos/nano-banana`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          image_url: coverUrl,
          style,
          set_as_cover: true,
          watermark: Boolean($("#edit-nb-watermark")?.checked),
        }),
      });
      if (res.ok && Array.isArray(res.photos)) {
        state.editPhotos = res.photos;
        renderEditPhotos();
        showToast("¡Foto Nano Banana subida y puesta de portada! 🍌⭐", 4500);
        loadItems({ silent: true, force: true });
      } else {
        showToast(res.error || "No se pudo crear la foto con Nano Banana", 5000);
      }
    } finally {
      $$("[data-edit-nb]").forEach((b) => (b.disabled = false));
      btn.textContent = orig;
    }
  })
);

$("#edit-back").addEventListener("click", () => closeModal("edit-modal"));

$("#btn-ai-improve").addEventListener("click", async () => {
  const btn = $("#btn-ai-improve");
  btn.disabled = true;
  btn.textContent = "✨ Mejorando anuncio...";
  try {
    const data = await api("ai/improve-item", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        title: $("#edit-title").value,
        description: $("#edit-description").value,
        price: $("#edit-price").value,
      }),
    });
    if (data.ok && data.result) {
      if (data.result.title) $("#edit-title").value = data.result.title.slice(0, 50);
      if (data.result.description) $("#edit-description").value = data.result.description.slice(0, 640);
      showToast("Texto mejorado con IA ✨ Revisa y guarda");
    } else {
      showToast(data.error || "Configura tu clave Gemini en Ajustes", 4000);
    }
  } finally {
    btn.disabled = false;
    btn.textContent = "✨ Mejorar título y descripción con IA";
  }
});

$("#edit-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  if (!state.activeItem) return;
  const data = await api(`items/${encodeURIComponent(state.activeItem.id)}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      title: $("#edit-title").value,
      price: $("#edit-price").value,
      description: $("#edit-description").value,
    }),
  });
  if (data.ok) {
    showToast("Anuncio actualizado ✓");
    $("#edit-modal").classList.add("hidden");
    loadItems();
  } else {
    showToast(data.error || "Error al guardar cambios");
  }
});

async function runItemAction(action, confirmMsg) {
  if (!state.activeItem) return;
  if (confirmMsg && !confirm(confirmMsg)) return;
  const data = await api(`items/${encodeURIComponent(state.activeItem.id)}/action`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ action }),
  });
  if (data.ok) {
    showToast("Acción completada ✓");
    $("#edit-modal").classList.add("hidden");
    loadItems();
  } else {
    showToast(data.error || "Error ejecutando acción");
  }
}

$("#btn-act-reserve").addEventListener("click", () =>
  runItemAction(state.activeItem?.reserved ? "unreserve" : "reserve")
);
$("#btn-act-sold").addEventListener("click", () =>
  runItemAction(state.activeItem?.sold ? "unsold" : "sold")
);
$("#btn-act-pause").addEventListener("click", () =>
  runItemAction("pause", "¿Pausar este anuncio?")
);
$("#btn-act-delete").addEventListener("click", () =>
  runItemAction("delete", "¿Borrar definitivamente este anuncio?")
);

async function triggerRepublish(itemId, useAi = false, btnEl = null, overrides = null) {
  const msg = useAi
    ? "La IA mejorará el título y descripción, publicará una copia NUEVA arriba del todo en Wallapop con tus mismas fotos y después borrará el antiguo. ¿Continuar?"
    : "Se publicará una copia NUEVA arriba del todo en Wallapop con tus mismas fotos y texto, y después se borrará el anuncio antiguo. ¿Continuar?";
  if (!confirm(msg)) return;
  const origTxt = btnEl ? btnEl.textContent : "";
  if (btnEl) {
    btnEl.disabled = true;
    btnEl.textContent = useAi ? "✨ IA + Resubiendo..." : "🚀 Resubiendo...";
  }
  try {
    const payload = { use_ai: useAi, ...(overrides || {}) };
    const data = await api(`items/${encodeURIComponent(itemId)}/republish`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (data.ok) {
      showToast(data.message || "¡Anuncio resubido arriba del todo! 🚀", 4500);
      closeModal("edit-modal");
      loadItems();
    } else {
      showToast(data.error || "No se pudo resubir el anuncio", 5000);
    }
  } finally {
    if (btnEl) {
      btnEl.disabled = false;
      btnEl.textContent = origTxt;
    }
  }
}

$("#btn-act-republish").addEventListener("click", () => {
  if (!state.activeItem) return;
  triggerRepublish(state.activeItem.id, false, $("#btn-act-republish"), {
    title: $("#edit-title").value,
    price: $("#edit-price").value,
    description: $("#edit-description").value,
  });
});

$("#btn-act-republish-ai").addEventListener("click", () => {
  if (!state.activeItem) return;
  triggerRepublish(state.activeItem.id, true, $("#btn-act-republish-ai"), {
    title: $("#edit-title").value,
    price: $("#edit-price").value,
    description: $("#edit-description").value,
  });
});

// --- Categories & Publish + AI Vision ---
async function loadCategories() {
  const data = await api("categories");
  if (data.ok && Array.isArray(data.categories)) {
    state.categories = data.categories;
  }
}

function selectCategory(id, path) {
  $("#pub-category").value = id;
  $("#pub-cat-selected").textContent = `${path} (${id})`;
  $("#pub-cat-results").classList.add("hidden");
  $$("#pub-cat-ai-chips .cat-chip").forEach((c) =>
    c.classList.toggle("active", c.dataset.id === String(id))
  );
}

$("#pub-cat-search").addEventListener("input", async () => {
  if (!state.categories.length) await loadCategories();
  const q = ($("#pub-cat-search").value || "").toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "").trim();
  const box = $("#pub-cat-results");
  if (!q) {
    box.classList.add("hidden");
    return;
  }
  const tokens = q.split(/\s+/).filter(Boolean);
  const matches = state.categories
    .filter((c) => {
      const norm = c.path.toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "");
      return tokens.every((t) => norm.includes(t));
    })
    .slice(0, 25);

  if (!matches.length) {
    box.innerHTML = `<div class="cat-option muted">Sin coincidencias</div>`;
  } else {
    box.innerHTML = matches
      .map((c) => `<button type="button" class="cat-option" data-id="${escapeHtml(c.id)}" data-path="${escapeHtml(c.path)}">${escapeHtml(c.path)}</button>`)
      .join("");
    $$("#pub-cat-results .cat-option[data-id]").forEach((btn) =>
      btn.addEventListener("click", () => {
        selectCategory(btn.dataset.id, btn.dataset.path);
        $("#pub-cat-search").value = "";
      })
    );
  }
  box.classList.remove("hidden");
});

$("#pub-shipping").addEventListener("change", () => {
  $("#pub-weight-wrap").classList.toggle("hidden", !$("#pub-shipping").checked);
});

function renderPublishPhotos() {
  const box = $("#pub-previews");
  const nbBox = $("#nb-studio-box");
  nbBox.classList.toggle("hidden", !state.publishPhotos.length);
  if (!state.publishPhotos.length) {
    box.innerHTML = "";
    return;
  }
  const n = state.publishPhotos.length;
  box.innerHTML = state.publishPhotos
    .map(
      (p, idx) => `
      <div class="photo-card-item">
        <div class="photo-thumb-wrap ${idx === 0 ? "cover" : ""}" data-photo-star="${idx}" title="${idx === 0 ? "Portada" : "Toca para poner de portada"}">
          <img src="${p.url}" alt="" />
          <button type="button" class="photo-del-btn" data-photo-del="${idx}" title="Quitar">✕</button>
          <span class="photo-badge">${idx === 0 ? "⭐ #1 Portada" : p.source === "ai" ? `🍌 #${idx + 1}` : `#${idx + 1}`}</span>
        </div>
        ${
          n > 1
            ? `<div class="photo-order-bar">
                 <button type="button" class="photo-ord-btn" data-photo-move="${idx}" data-dir="-1" ${idx === 0 ? "disabled" : ""}>◀</button>
                 <button type="button" class="photo-ord-btn star" data-photo-star="${idx}" ${idx === 0 ? "disabled" : ""}>⭐</button>
                 <button type="button" class="photo-ord-btn" data-photo-move="${idx}" data-dir="1" ${idx === n - 1 ? "disabled" : ""}>▶</button>
               </div>`
            : ""
        }
      </div>`
    )
    .join("");
  $$("[data-photo-del]").forEach((btn) =>
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const idx = Number(btn.dataset.photoDel);
      state.publishPhotos.splice(idx, 1);
      renderPublishPhotos();
    })
  );
  $$("[data-photo-star]").forEach((el) =>
    el.addEventListener("click", (e) => {
      e.stopPropagation();
      const idx = Number(el.dataset.photoStar);
      if (idx > 0 && idx < state.publishPhotos.length) {
        const [picked] = state.publishPhotos.splice(idx, 1);
        state.publishPhotos.unshift(picked);
        renderPublishPhotos();
        showToast("Foto puesta como portada ⭐");
      }
    })
  );
  $$("[data-photo-move]").forEach((btn) =>
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const idx = Number(btn.dataset.photoMove);
      const target = idx + Number(btn.dataset.dir);
      if (target < 0 || target >= state.publishPhotos.length) return;
      [state.publishPhotos[idx], state.publishPhotos[target]] = [state.publishPhotos[target], state.publishPhotos[idx]];
      renderPublishPhotos();
    })
  );
}

$("#pub-photos").addEventListener("change", () => {
  Array.from($("#pub-photos").files || []).forEach((f) => {
    state.publishPhotos.push({ file: f, url: URL.createObjectURL(f), source: "user" });
  });
  $("#pub-photos").value = "";
  renderPublishPhotos();
});

$$("[data-nb-style]").forEach((btn) =>
  btn.addEventListener("click", async () => {
    if (!state.publishPhotos.length) return showToast("Sube primero al menos una foto");
    const style = btn.dataset.nbStyle;
    const orig = btn.textContent;
    $$("[data-nb-style]").forEach((b) => (b.disabled = true));
    btn.textContent = "🍌 Creando...";
    try {
      const compressed = await compressImageForAI(state.publishPhotos[0].file, 1280);
      const fd = new FormData();
      fd.append("photo", compressed, "source.jpg");
      fd.append("style", style);
      fd.append("watermark", $("#pub-nb-watermark")?.checked ? "true" : "false");
      const data = await api("ai/enhance-photo", { method: "POST", body: fd });
      if (data.ok && data.image_b64) {
        const mime = data.mime_type || "image/png";
        const bin = atob(data.image_b64);
        const bytes = new Uint8Array(bin.length);
        for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
        const ext = mime.includes("jpeg") ? "jpg" : "png";
        const file = new File([bytes], `nano_banana_${style}_${Date.now()}.${ext}`, { type: mime });
        state.publishPhotos.unshift({ file, url: URL.createObjectURL(file), source: "ai" });
        renderPublishPhotos();
        showToast("¡Foto creada con Nano Banana y puesta de portada! 🍌✨", 4000);
      } else {
        showToast(data.error || "No se pudo generar la foto con Nano Banana", 5000);
      }
    } finally {
      $$("[data-nb-style]").forEach((b) => (b.disabled = false));
      btn.textContent = orig;
    }
  })
);

function updatePublishGramsPreview() {
  const box = $("#pub-grams-cost");
  const gramsEl = $("#pub-ai-grams");
  if (!box || !gramsEl) return;
  const grams = Number(String(gramsEl.value || "").replace(",", "."));
  if (!grams || grams <= 0 || Number.isNaN(grams)) {
    box.classList.add("hidden");
    box.innerHTML = "";
    return;
  }
  const r = state.rates3d || {};
  const filRate = Number(r.filament_eur_kg ?? 11);
  const elecRate = Number(r.electricity_eur_h ?? 0.06);
  const wearRate = Number(r.wear_eur_h ?? 0.15);
  const laborRate = Number(r.labor_eur_h ?? 10);
  const packRate = Number(r.packaging_eur ?? 0.5);

  const cFil = (grams / 1000) * filRate;
  const estHours = Math.max(0.3, Math.round((grams / 30) * 10) / 10);
  const cMachine = estHours * (elecRate + wearRate);
  const cLabor = (10 / 60) * laborRate;
  const totalCost = cFil + cMachine + cLabor + packRate;

  const priceVal = Number($("#pub-price")?.value || 0);
  let profitHtml = "";
  if (priceVal > 0) {
    const profit = priceVal - totalCost;
    const cls = profit > 0 ? "accent-txt" : "warn-txt";
    profitHtml = ` · Beneficio est.: <strong class="${cls}">${profit >= 0 ? "+" : ""}${fmtEur(profit)}</strong>`;
  }
  const gLabel = Number.isInteger(grams) ? String(grams) : grams.toFixed(1).replace(".", ",");
  box.innerHTML = `🧵 <strong>${gLabel} g</strong> · Filamento: <strong>${fmtEur(cFil)}</strong> · Coste est.: <strong>~${fmtEur(totalCost)}</strong>${profitHtml}`;
  box.classList.remove("hidden");
}

if ($("#pub-ai-grams")) {
  $("#pub-ai-grams").addEventListener("input", updatePublishGramsPreview);
}
if ($("#pub-price")) {
  $("#pub-price").addEventListener("input", updatePublishGramsPreview);
}

$("#btn-ai-photo").addEventListener("click", async () => {
  if (!state.publishPhotos.length) return showToast("Sube primero al menos una foto");
  const btn = $("#btn-ai-photo");
  btn.disabled = true;
  btn.textContent = "✨ Analizando foto y categorías...";
  try {
    const compressed = await compressImageForAI(state.publishPhotos[0].file);
    const fd = new FormData();
    fd.append("photo", compressed, "photo.jpg");
    fd.append("hint", $("#pub-ai-hint").value.trim());
    const gramsVal = ($("#pub-ai-grams")?.value || "").trim();
    if (gramsVal && Number(gramsVal.replace(",", ".")) > 0) {
      fd.append("grams", gramsVal);
    }
    const data = await api("ai/describe-photo", { method: "POST", body: fd });
    if (data.ok && data.result) {
      const r = data.result;
      if (r.title) $("#pub-title").value = String(r.title).slice(0, 50);
      if (r.description) $("#pub-description").value = String(r.description).slice(0, 640);
      if (r.price != null) $("#pub-price").value = r.price;
      if (r.condition) $("#pub-condition").value = r.condition;
      if (r.max_weight_kg && $(`#pub-weight option[value="${r.max_weight_kg}"]`)) {
        $("#pub-weight").value = String(r.max_weight_kg);
      }
      if (r.category_leaf_id && r.category_path) {
        selectCategory(r.category_leaf_id, r.category_path);
      }
      const chipsBox = $("#pub-cat-ai-chips");
      if (Array.isArray(r.category_suggestions) && r.category_suggestions.length) {
        chipsBox.innerHTML = r.category_suggestions
          .map(
            (s, i) =>
              `<button type="button" class="cat-chip ${i === 0 ? "active" : ""}" data-id="${escapeHtml(s.id)}" data-path="${escapeHtml(s.path)}">✨ ${escapeHtml(s.path)}</button>`
          )
          .join("");
        $$("#pub-cat-ai-chips .cat-chip").forEach((c) =>
          c.addEventListener("click", () => selectCategory(c.dataset.id, c.dataset.path))
        );
        chipsBox.classList.remove("hidden");
      }
      updatePublishGramsPreview();
      showToast(
        r.cost_info
          ? `¡Anuncio rellenado con precio calculado para ${r.cost_info.grams} g! 🧵✨`
          : "¡Anuncio, #hashtags y categoría rellenados con IA! ✨",
        3800
      );
    } else {
      showToast(data.error || "Configura tu clave Gemini en Ajustes", 4500);
    }
  } finally {
    btn.disabled = false;
    btn.textContent = "✨ Rellenar anuncio con IA desde la foto";
  }
});

function resetPublishForm() {
  $("#publish-form").reset();
  state.publishPhotos = [];
  renderPublishPhotos();
  if ($("#pub-grams-cost")) {
    $("#pub-grams-cost").classList.add("hidden");
    $("#pub-grams-cost").innerHTML = "";
  }
  $("#pub-cat-search").value = "";
  $("#pub-cat-results").classList.add("hidden");
  $("#pub-cat-ai-chips").classList.add("hidden");
  $("#pub-cat-ai-chips").innerHTML = "";
  $("#pub-best-time-reason").classList.add("hidden");
  $("#pub-market-box").classList.add("hidden");
  $("#pub-weight-wrap").classList.remove("hidden");
  selectCategory("10088", "Otros / General");
}

async function loadScheduled() {
  const data = await api("scheduled");
  const card = $("#scheduled-card");
  if (!data.ok || !data.jobs || !data.jobs.length) {
    card.classList.add("hidden");
    return;
  }
  card.classList.remove("hidden");
  $("#scheduled-list").innerHTML = data.jobs
    .map((j) => {
      const badge =
        j.status === "pending" ? "⏳ Pendiente" : j.status === "published" ? "✅ Publicado" : "❌ Error";
      return `
        <div class="log-row">
          <div><strong>${escapeHtml(badge)}</strong> · ${escapeHtml(j.title)} (${j.price} €)</div>
          <div class="muted">Programado: ${escapeHtml((j.publish_at || "").replace("T", " "))} · ${j.photos_count || 1} foto(s)</div>
          ${j.result_message ? `<div class="${j.status === "published" ? "log-reply" : "log-warn"}">${escapeHtml(j.result_message)}</div>` : ""}
          ${
            j.status === "pending"
              ? `<div class="sched-actions">
                   <button type="button" class="btn btn-primary" data-sched-run="${escapeHtml(j.id)}">Publicar ya</button>
                   <button type="button" class="btn btn-danger" data-sched-del="${escapeHtml(j.id)}">Cancelar</button>
                 </div>`
              : `<div class="sched-actions">
                   <button type="button" class="btn btn-secondary" data-sched-del="${escapeHtml(j.id)}">Quitar</button>
                 </div>`
          }
        </div>`;
    })
    .join("");
  $$("[data-sched-del]").forEach((b) =>
    b.addEventListener("click", async () => {
      await api(`scheduled/${encodeURIComponent(b.dataset.schedDel)}`, { method: "DELETE" });
      showToast("Eliminado de la cola");
      loadScheduled();
    })
  );
  $$("[data-sched-run]").forEach((b) =>
    b.addEventListener("click", async () => {
      b.disabled = true;
      b.textContent = "Publicando...";
      const res = await api(`scheduled/${encodeURIComponent(b.dataset.schedRun)}/run`, { method: "POST" });
      showToast(res.ok ? "¡Publicado en Wallapop! 🎉" : (res.message || "Error al publicar"), 4000);
      loadScheduled();
      if (res.ok) state.items = [];
    })
  );
}

$("#btn-ai-best-time").addEventListener("click", async () => {
  const btn = $("#btn-ai-best-time");
  btn.disabled = true;
  btn.textContent = "Calculando...";
  try {
    const data = await api("ai/best-time", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        title: $("#pub-title").value,
        price: $("#pub-price").value,
        category_path: $("#pub-cat-selected").textContent,
      }),
    });
    if (data.ok && data.result && data.result.publish_at) {
      $("#pub-schedule-at").value = data.result.publish_at.slice(0, 16);
      const r = $("#pub-best-time-reason");
      r.textContent = `✨ ${data.result.reason || "Hora óptima sugerida por IA"}`;
      r.classList.remove("hidden");
      showToast("Mejor hora sugerida por IA ✨");
    } else {
      showToast(data.error || "No se pudo sugerir hora");
    }
  } finally {
    btn.disabled = false;
    btn.textContent = "✨ Mejor hora IA";
  }
});

$("#btn-schedule-publish").addEventListener("click", async () => {
  if (!state.publishPhotos.length) return showToast("Sube al menos una foto");
  if (!$("#pub-title").value.trim() || !$("#pub-price").value.trim()) {
    return showToast("Rellena título y precio");
  }
  if (!$("#pub-schedule-at").value) {
    return showToast("Elige fecha y hora (o pulsa ✨ Mejor hora IA)");
  }
  const btn = $("#btn-schedule-publish");
  btn.disabled = true;
  btn.textContent = "Programando...";
  try {
    const fd = new FormData();
    state.publishPhotos.forEach((p) => fd.append("photos", p.file));
    fd.append("title", $("#pub-title").value);
    fd.append("price", $("#pub-price").value);
    fd.append("condition", $("#pub-condition").value);
    fd.append("category_leaf_id", $("#pub-category").value);
    fd.append("category_path", $("#pub-cat-selected").textContent);
    fd.append("description", $("#pub-description").value);
    fd.append("shipping_allowed", $("#pub-shipping").checked ? "true" : "false");
    fd.append("max_weight_kg", $("#pub-weight").value);
    fd.append("publish_at", $("#pub-schedule-at").value);
    fd.append("target_profiles", getSelectedPublishProfiles());

    const data = await api("scheduled", { method: "POST", body: fd });
    if (data.ok) {
      showToast(`📅 Programado para ${data.publish_at.replace("T", " ")} ✓`, 4000);
      resetPublishForm();
      loadScheduled();
    } else {
      showToast(data.error || "Error al programar");
    }
  } finally {
    btn.disabled = false;
    btn.textContent = "📅 Programar";
  }
});

$("#btn-cancel-publish").addEventListener("click", () => {
  const hasContent =
    $("#pub-title").value.trim() ||
    $("#pub-description").value.trim() ||
    state.publishPhotos.length > 0;
  if (hasContent && !confirm("¿Descartar este borrador de anuncio?")) return;
  resetPublishForm();
  showToast("Borrador cancelado");
});

$("#publish-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  if (!state.publishPhotos.length) return showToast("Sube al menos una foto");
  const btn = $("#btn-publish");
  btn.disabled = true;
  btn.textContent = "Publicando...";
  try {
    const fd = new FormData();
    state.publishPhotos.forEach((p) => fd.append("photos", p.file));
    fd.append("title", $("#pub-title").value);
    fd.append("price", $("#pub-price").value);
    fd.append("condition", $("#pub-condition").value);
    fd.append("category_leaf_id", $("#pub-category").value);
    fd.append("description", $("#pub-description").value);
    fd.append("shipping_allowed", $("#pub-shipping").checked ? "true" : "false");
    fd.append("max_weight_kg", $("#pub-weight").value);
    fd.append("target_profiles", getSelectedPublishProfiles());

    const data = await api("items/publish", { method: "POST", body: fd });
    if (data.ok) {
      showToast(data.message || "¡Artículo publicado en Wallapop! 🎉", 4000);
      resetPublishForm();
      state.items = [];
      switchTab("items");
    } else {
      showToast(data.error || "Error al publicar");
    }
  } finally {
    btn.disabled = false;
    btn.textContent = "Publicar en Wallapop";
  }
});

// --- Session Settings ---
$("#btn-save-cookies").addEventListener("click", async () => {
  const cookies = $("#cookies-input").value.trim();
  if (!cookies) return showToast("Pega primero las cookies");
  const btn = $("#btn-save-cookies");
  btn.disabled = true;
  try {
    const data = await api("session/cookies", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ cookies }),
    });
    if (data.ok) {
      $("#cookies-input").value = "";
      showToast("Sesión guardada y conectada ✓");
      await loadStatus();
      loadInbox();
      switchTab("chats");
    } else {
      showToast(data.error || "Error guardando cookies", 4500);
    }
  } finally {
    btn.disabled = false;
  }
});

$("#btn-login-wp").addEventListener("click", async () => {
  const email = $("#wp-email").value.trim();
  const password = $("#wp-pass").value;
  if (!email || !password) return showToast("Introduce email y contraseña");
  const data = await api("session/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, password }),
  });
  if (data.ok) {
    $("#wp-pass").value = "";
    showToast("Sesión iniciada ✓");
    await loadStatus();
    loadInbox();
    switchTab("chats");
  } else {
    showToast(data.error || "No se pudo iniciar sesión", 4500);
  }
});

$("#btn-logout-wp").addEventListener("click", async () => {
  if (!confirm("¿Cerrar tu sesión de Wallapop en este servidor?")) return;
  await api("session/logout", { method: "POST" });
  state.conversations = [];
  state.items = [];
  showToast("Sesión cerrada");
  loadStatus();
});

// --- App Password Lock ---
$("#lock-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const pwd = $("#lock-password").value;
  const err = $("#lock-error");
  err.classList.add("hidden");
  const data = await api("auth/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ password: pwd }),
  });
  if (data.ok) {
    $("#lock-password").value = "";
    bootApp();
  } else {
    err.textContent = data.error || "Contraseña incorrecta";
    err.classList.remove("hidden");
  }
});

async function refreshAll(silent = false) {
  const btn = $("#btn-refresh");
  btn.classList.add("spinning");
  try {
    const ok = await loadStatus();
    const active = state.currentTab;
    if (active === "dashboard") { await loadOrders3D(); loadBambu(); loadDashSales(); loadUptime(); loadHaHealth(); }
    if (ok) {
      if (active === "chats") await loadInbox();
      else loadInbox();
      if (active === "items") await loadItems({ force: !silent });
    }
    if (!silent) showToast("Actualizado ✓");
  } finally {
    setTimeout(() => btn.classList.remove("spinning"), 350);
  }
}

$("#btn-refresh").addEventListener("click", () => refreshAll(false));

document.addEventListener("visibilitychange", async () => {
  if (document.visibilityState !== "visible") {
    state.lastVisibleAt = Date.now();
    return;
  }
  const awayMs = Date.now() - (state.lastVisibleAt || 0);
  state.lastVisibleAt = Date.now();
  if (awayMs < 10000) return;
  try {
    const st = await api("status");
    if (st.version && st.version !== CLIENT_VERSION) {
      showToast(`Nueva versión v${st.version} detectada, actualizando...`, 2000);
      setTimeout(() => window.location.reload(), 600);
      return;
    }
    refreshAll(true);
  } catch (_) {}
});

// --- 3D + Web + Expenses Dashboard ---
function monthKeyFromTs(ts) {
  const d = new Date(ts || Date.now());
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
}

function monthLabel(ym) {
  const [y, m] = ym.split("-");
  const d = new Date(Number(y), Number(m) - 1, 1);
  const name = d.toLocaleDateString("es-ES", { month: "short", year: "numeric" });
  return name.charAt(0).toUpperCase() + name.slice(1);
}

function populateMonthFilter() {
  const sel = $("#dash-month-filter");
  const months = new Set();
  state.orders3d.forEach((o) => months.add(monthKeyFromTs(o.created_at || o.updated_at)));
  state.expenses.forEach((e) => months.add(monthKeyFromTs(e.created_at || e.updated_at)));
  const sorted = Array.from(months).sort().reverse();
  sel.innerHTML =
    `<option value="all">📅 Todos los meses</option>` +
    sorted.map((ym) => `<option value="${ym}">${monthLabel(ym)}</option>`).join("");
  if (state.monthFilter !== "all" && !months.has(state.monthFilter)) {
    state.monthFilter = "all";
  }
  sel.value = state.monthFilter;
}

function getMonthFilteredData() {
  const mf = state.monthFilter;
  const orders = mf === "all" ? state.orders3d : state.orders3d.filter((o) => monthKeyFromTs(o.created_at || o.updated_at) === mf);
  const expenses = mf === "all" ? state.expenses : state.expenses.filter((e) => monthKeyFromTs(e.created_at || e.updated_at) === mf);
  return { orders, expenses };
}

function updateDashboardSummary() {
  const { orders, expenses } = getMonthFilteredData();
  const delivered = orders.filter((o) => o.status === "delivered");
  const unpaid = orders.filter((o) => o.status !== "cancelled" && !o.paid);
  const rev3d = delivered.filter((o) => (o.category || "3d") === "3d").reduce((a, o) => a + Number(o.price || 0), 0);
  const revWeb = delivered.filter((o) => (o.category || "3d") === "web").reduce((a, o) => a + Number(o.price || 0), 0);
  const totalRev = rev3d + revWeb;
  const orderCosts = delivered.reduce((a, o) => a + Number(o.total_cost || 0), 0);
  const expTotal = expenses.reduce((a, e) => a + Number(e.amount || 0), 0);
  const totalCosts = orderCosts + expTotal;
  const netProfit = totalRev - totalCosts;
  const unpaidTotal = unpaid.reduce((a, o) => a + Number(o.price || 0), 0);

  $("#dash-profit").textContent = fmtEur(netProfit);
  $("#dash-profit").style.color = netProfit < 0 ? "var(--danger)" : "";
  $("#dash-revenue").textContent = fmtEur(totalRev);
  $("#dash-rev-split").textContent = `3D: ${Math.round(rev3d)}€ · Web: ${Math.round(revWeb)}€`;
  $("#dash-costs").textContent = fmtEur(totalCosts);
  $("#dash-cost-split").textContent = `Ped: ${Math.round(orderCosts)}€ · Fil: ${Math.round(expTotal)}€`;
  $("#dash-unpaid").textContent = fmtEur(unpaidTotal);

  const beWrap = $("#dash-breakeven");
  if (beWrap) {
    if (expTotal > 0) {
      const pct = Math.min(100, Math.round((totalRev / expTotal) * 100));
      const diff = expTotal - totalRev;
      $("#breakeven-fill").style.width = `${pct}%`;
      $("#breakeven-label").textContent =
        diff <= 0
          ? `100% cubierto ✅ · +${fmtEur(Math.abs(diff))} puro`
          : `${pct}% · faltan ${fmtEur(diff)}`;
      beWrap.classList.remove("hidden");
    } else {
      beWrap.classList.add("hidden");
    }
  }
}

function renderMonthlyChart() {
  const box = $("#dash-chart-bars");
  const buckets = new Map();
  const now = new Date();
  for (let i = 5; i >= 0; i--) {
    const d = new Date(now.getFullYear(), now.getMonth() - i, 1);
    const ym = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
    buckets.set(ym, { rev: 0, cost: 0 });
  }
  state.orders3d.forEach((o) => {
    if (o.status !== "delivered") return;
    const ym = monthKeyFromTs(o.created_at || o.updated_at);
    if (!buckets.has(ym)) return;
    const b = buckets.get(ym);
    b.rev += Number(o.price || 0);
    b.cost += Number(o.total_cost || 0);
  });
  state.expenses.forEach((e) => {
    const ym = monthKeyFromTs(e.created_at || e.updated_at);
    if (!buckets.has(ym)) return;
    buckets.get(ym).cost += Number(e.amount || 0);
  });

  let maxVal = 1;
  buckets.forEach((b) => {
    maxVal = Math.max(maxVal, b.rev, b.cost);
  });
  box.innerHTML = Array.from(buckets.entries())
    .map(([ym, b]) => {
      const hIn = Math.max(2, Math.round((b.rev / maxVal) * 74));
      const hOut = Math.max(2, Math.round((b.cost / maxVal) * 74));
      const net = Math.round(b.rev - b.cost);
      const shortLbl = new Date(Number(ym.slice(0, 4)), Number(ym.slice(5)) - 1, 1).toLocaleDateString("es-ES", { month: "short" });
      return `
        <div class="chart-col">
          <div class="chart-val" style="color:${net < 0 ? "var(--danger)" : "var(--accent)"}">${net >= 0 ? "+" : ""}${net}€</div>
          <div class="chart-pair">
            <div class="chart-bar in" style="height:${hIn}px" title="Ingresos: ${fmtEur(b.rev)}"></div>
            <div class="chart-bar out" style="height:${hOut}px" title="Gastos: ${fmtEur(b.cost)}"></div>
          </div>
          <div class="chart-lbl">${shortLbl}</div>
        </div>`;
    })
    .join("");
}

async function loadOrders3D() {
  const data = await api("orders3d");
  if (!data.ok) return;
  state.orders3d = data.orders || [];
  state.expenses = data.expenses || [];
  if (data.rates) state.rates3d = data.rates;
  populateMonthFilter();
  updateDashboardSummary();
  renderMonthlyChart();
  renderOrders3D();
  renderPrintQueue();
}

$("#dash-month-filter").addEventListener("change", () => {
  state.monthFilter = $("#dash-month-filter").value;
  updateDashboardSummary();
  renderOrders3D();
});

$("#btn-toggle-chart").addEventListener("click", () => {
  $("#dash-chart-card").classList.toggle("hidden");
});

$("#btn-export-csv").addEventListener("click", () => {
  const { orders, expenses } = getMonthFilteredData();
  const rows = [["Fecha", "Tipo", "Concepto", "Cliente", "Estado", "Cobrado", "Ingresos (€)", "Gastos/Costes (€)", "Beneficio (€)", "Gramos", "Horas", "Notas"]];
  const esc = (v) => `"${String(v ?? "").replace(/"/g, '""')}"`;
  orders.forEach((o) => {
    const dt = new Date(o.created_at || Date.now()).toLocaleDateString("es-ES");
    rows.push([
      dt,
      (o.category || "3d") === "web" ? "Web" : "Pedido 3D",
      o.title,
      o.client || "",
      o.status,
      o.paid ? "Sí" : "No",
      Number(o.price || 0).toFixed(2).replace(".", ","),
      Number(o.total_cost || 0).toFixed(2).replace(".", ","),
      Number(o.profit || 0).toFixed(2).replace(".", ","),
      o.grams || 0,
      o.print_hours || 0,
      o.notes || "",
    ]);
  });
  expenses.forEach((e) => {
    const dt = new Date(e.created_at || Date.now()).toLocaleDateString("es-ES");
    rows.push([
      dt,
      "Gasto Filamento",
      e.title,
      "",
      "pagado",
      "Sí",
      "0,00",
      Number(e.amount || 0).toFixed(2).replace(".", ","),
      (-Number(e.amount || 0)).toFixed(2).replace(".", ","),
      e.grams || 0,
      0,
      e.notes || "",
    ]);
  });
  const csv = "\uFEFF" + rows.map((r) => r.map(esc).join(";")).join("\r\n");
  const blob = new Blob([csv], { type: "text/csv;charset=utf-8;" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = `SBFORMA_${state.monthFilter === "all" ? "completo" : state.monthFilter}.csv`;
  a.click();
  showToast("CSV exportado para Excel 📤");
});

function renderExpenseCard(e) {
  const dateStr = e.created_at ? formatTime(e.created_at) : "";
  return `
    <div class="order-card expense-card" data-exp-id="${escapeHtml(e.id)}">
      <div class="order-top">
        <span class="order-title">🧵 ${escapeHtml(e.title)}</span>
        <span class="order-profit neg">-${fmtEur(e.amount)}</span>
      </div>
      <div class="order-meta" style="justify-content:space-between;align-items:center;">
        <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;">
          <span class="ord-badge cancelled">Gasto</span>
          ${e.grams ? `<span>${e.grams}g</span>` : ""}
          ${e.notes ? `<span>${escapeHtml(e.notes)}</span>` : ""}
          ${dateStr ? `<span>${dateStr}</span>` : ""}
        </div>
        <div class="card-actions">
          <button type="button" class="btn-dup-inline" data-dup-exp="${escapeHtml(e.id)}">🔁 Duplicar</button>
          <button type="button" class="btn-dismiss-cold" data-del-exp="${escapeHtml(e.id)}" title="Borrar">✕</button>
        </div>
      </div>
    </div>`;
}

function renderOrders3D() {
  const box = $("#orders-list");
  const { orders, expenses } = getMonthFilteredData();

  if (state.orderFilter === "expenses") {
    if (!expenses.length) {
      box.innerHTML = `
        <div class="empty-card">
          <h3>Sin gastos registrados</h3>
          <p>Usa el botón <strong>🧵 + Gasto</strong> para apuntar compras de bobinas o escanear una factura con IA.</p>
        </div>`;
      return;
    }
    box.innerHTML = expenses.map(renderExpenseCard).join("");
    bindExpenseDeleteButtons();
    return;
  }

  const filtered = orders.filter((o) => {
    const cat = (o.category || "3d").toLowerCase();
    if (state.orderFilter === "3d") return cat === "3d";
    if (state.orderFilter === "web") return cat === "web";
    if (state.orderFilter === "in_progress") return ["queued", "printing", "ready_to_ship", "shipped", "in_progress"].includes(o.status);
    if (state.orderFilter === "delivered") return o.status === "delivered";
    if (state.orderFilter === "unpaid") return o.status !== "cancelled" && !o.paid;
    if (state.orderFilter === "cancelled") return o.status === "cancelled";
    return true;
  });

  const showExpensesToo = state.orderFilter === "all" && expenses.length > 0;
  if (!filtered.length && !showExpensesToo) {
    const fil = Number(state.rates3d.filament_eur_kg || 11).toFixed(0);
    box.innerHTML = `
      <div class="empty-card">
        <h3>${state.orders3d.length ? "Sin registros en este filtro" : "Todavía no hay pedidos"}</h3>
        <p>Apunta pedidos 3D (filamento a ${fil} €/kg, luz, desgaste), ingresos de tu página web o compras de filamento.</p>
      </div>`;
    return;
  }

  const ordersHtml = filtered
    .map((o) => {
      const cat = (o.category || "3d").toLowerCase();
      const stMap = {
        queued: "⏳ En cola",
        printing: "🖨️ Imprimiendo",
        ready_to_ship: "📦 Pdte. entrega",
        shipped: "🚚 Entregado para enviar",
        in_progress: "⏳ En curso",
        delivered: "✅ Entregado",
        cancelled: "❌ Cancelado",
      };
      const stLabel = stMap[o.status] || "⏳ En cola";
      const catBadge = cat === "web"
        ? `<span class="ord-badge web">🌐 Web</span>`
        : `<span class="ord-badge cat3d">🖨️ 3D</span>`;
      const techMeta = cat === "web"
        ? `<span>Ingreso: ${fmtEur(o.price)}${o.total_cost ? ` · Coste: ${fmtEur(o.total_cost)}` : ""}</span>`
        : `<span>Venta: ${fmtEur(o.price)} · Coste: ${fmtEur(o.total_cost)}</span><span>${o.grams || 0}g · ${o.print_hours || 0}h</span>`;
      return `
        <div class="order-card" data-ord-id="${escapeHtml(o.id)}">
          <div class="order-top">
            <span class="order-title">${escapeHtml(o.title)}</span>
            <span class="order-profit ${o.profit < 0 ? "neg" : ""}">${o.profit >= 0 ? "+" : ""}${fmtEur(o.profit)}</span>
          </div>
          <div class="order-meta" style="justify-content:space-between;align-items:center;">
            <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;">
              ${catBadge}
              <span class="ord-badge ${o.status}">${stLabel}</span>
              ${!o.paid && o.status !== "cancelled" ? `<span class="ord-badge unpaid">Sin cobrar</span>` : ""}
              ${o.client ? `<span>👤 ${escapeHtml(o.client)}</span>` : ""}
              ${techMeta}
            </div>
            <button type="button" class="btn-dup-inline" data-dup-ord="${escapeHtml(o.id)}">🔁 Duplicar</button>
          </div>
        </div>`;
    })
    .join("");

  const expHtml = showExpensesToo ? expenses.map(renderExpenseCard).join("") : "";
  box.innerHTML = ordersHtml + expHtml;

  $$(".order-card[data-ord-id]").forEach((card) =>
    card.addEventListener("click", () => openOrderModal(card.dataset.ordId))
  );
  $$("[data-dup-ord]").forEach((btn) =>
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      openOrderModal(btn.dataset.dupOrd, true);
    })
  );
  bindExpenseDeleteButtons();
}

function bindExpenseDeleteButtons() {
  $$(".expense-card[data-exp-id]").forEach((card) =>
    card.addEventListener("click", () => openExpenseModal(card.dataset.expId))
  );
  $$("[data-dup-exp]").forEach((btn) =>
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      openExpenseModal(btn.dataset.dupExp, true);
    })
  );
  $$("[data-del-exp]").forEach((btn) =>
    btn.addEventListener("click", async (e) => {
      e.stopPropagation();
      if (!confirm("¿Borrar este gasto?")) return;
      await api(`expenses/${encodeURIComponent(btn.dataset.delExp)}`, { method: "DELETE" });
      showToast("Gasto borrado");
      loadOrders3D();
    })
  );
}

$$("#orders-filters .pill").forEach((p) =>
  p.addEventListener("click", () => {
    $$("#orders-filters .pill").forEach((x) => x.classList.remove("active"));
    p.classList.add("active");
    state.orderFilter = p.dataset.filter;
    renderOrders3D();
  })
);

function syncOrderCategoryFields() {
  const isWeb = $("#ord-category").value === "web";
  $("#ord-3d-fields").classList.toggle("hidden", isWeb);
  $("#ord-title-label").textContent = isWeb ? "Proyecto Web / Servicio" : "Producto / encargo 3D";
  $("#ord-extra-label").textContent = isWeb ? "Costes / dominio / extras (€)" : "Embalaje / extras (€)";
  updateOrderLiveCalc();
}

$("#ord-category").addEventListener("change", () => {
  if ($("#ord-category").value === "web" && !$("#ord-id").value) {
    $("#ord-grams").value = 0;
    $("#ord-hours").value = 0;
    $("#ord-labor").value = 0;
    $("#ord-extra").value = 0;
  }
  syncOrderCategoryFields();
});

function updateOrderLiveCalc() {
  const r = state.rates3d;
  const isWeb = $("#ord-category").value === "web";
  const price = Number($("#ord-price").value || 0);
  const grams = isWeb ? 0 : Number($("#ord-grams").value || 0);
  const hours = isWeb ? 0 : Number($("#ord-hours").value || 0);
  const labor = Number($("#ord-labor").value || 0);
  const extra = Number($("#ord-extra").value || 0);
  const filSel = $("#ord-filament-type");
  const customFil = filSel?.options[filSel.selectedIndex]?.dataset?.price;
  const filRate = customFil ? Number(customFil) : Number(r.filament_eur_kg || 11);
  const cost =
    (grams / 1000) * filRate +
    hours * Number(r.electricity_eur_h || 0.06) +
    hours * Number(r.wear_eur_h || 0.15) +
    (labor / 60) * Number(r.labor_eur_h || 10) +
    extra;
  const profit = price - cost;
  $("#calc-cost").textContent = fmtEur(cost);
  $("#calc-profit").textContent = `${profit >= 0 ? "+" : ""}${fmtEur(profit)}`;
}

["#ord-price", "#ord-grams", "#ord-hours", "#ord-labor", "#ord-extra"].forEach((sel) =>
  $(sel).addEventListener("input", updateOrderLiveCalc)
);
$("#ord-filament-type")?.addEventListener("change", updateOrderLiveCalc);

function openOrderModal(orderId = null, asDuplicate = false) {
  const existing = orderId ? state.orders3d.find((x) => x.id === orderId) : null;
  const isEdit = Boolean(existing && !asDuplicate);
  $("#order-modal-title").textContent = asDuplicate
    ? "🔁 Duplicar pedido / ingreso"
    : isEdit
      ? "Editar pedido / ingreso"
      : "Nuevo pedido / ingreso";
  $("#ord-id").value = isEdit ? existing.id : "";
  $("#ord-category").value = existing ? (existing.category || "3d") : "3d";
  $("#ord-title").value = existing ? existing.title : "";
  $("#ord-client").value = existing ? existing.client || "" : "";
  $("#ord-price").value = existing ? existing.price : "";
  $("#ord-grams").value = existing ? existing.grams : 0;
  $("#ord-hours").value = existing ? existing.print_hours : 0;
  if ($("#ord-filament-type")) {
    $("#ord-filament-type").value = existing?.filament_type || "";
  }
  $("#ord-labor").value = existing ? existing.labor_minutes : 10;
  $("#ord-extra").value = existing ? existing.extra_cost : (state.rates3d.packaging_eur ?? 0.5);
  $("#ord-status").value = isEdit ? (existing.status === "in_progress" ? "queued" : existing.status) : "queued";
  $("#ord-paid").checked = isEdit ? Boolean(existing.paid) : false;
  $("#ord-notes").value = existing ? existing.notes || "" : "";
  $("#btn-ord-duplicate").classList.toggle("hidden", !isEdit);
  $("#btn-ord-delete").classList.toggle("hidden", !isEdit);
  syncOrderCategoryFields();
  renderOrderPrintsBox(isEdit ? existing : null);
  openModal("order-modal");
}

function findSaleForConv(conv) {
  const itemTitle = String(conv?.item?.title || "").toLowerCase().trim();
  const buyer = String(conv?.with_user?.name || "").toLowerCase().trim();
  return (state.salesOngoing || []).find((s) => {
    const st = String(s.title || "").toLowerCase();
    const sb = String(s.buyer || "").toLowerCase();
    return (itemTitle && (st.includes(itemTitle) || itemTitle.includes(st))) && (!buyer || !sb || sb.includes(buyer.split(" ")[0]));
  }) || (state.salesOngoing || []).find((s) => itemTitle && String(s.title || "").toLowerCase().includes(itemTitle));
}

async function renderOrderPrintsBox(existing) {
  const box = $("#ord-prints-box");
  const list = $("#ord-prints-list");
  const sel = $("#ord-add-print-sel");
  if (!box || !list || !sel) return;
  if (!existing || (existing.category || "3d") !== "3d") {
    box.classList.add("hidden");
    return;
  }
  box.classList.remove("hidden");
  const prints = existing.linked_prints || [];
  list.innerHTML = prints.length
    ? prints
        .map(
          (p) => `
          <div class="log-row" style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
            <div style="min-width:0;">
              <div style="font-weight:700;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${escapeHtml(p.task_name)}</div>
              <div class="muted">🧵 ${p.grams} g · ⏱️ ${p.hours} h</div>
            </div>
            <button type="button" class="btn-dismiss-cold" data-rm-print="${escapeHtml(p.key)}" title="Quitar">✕</button>
          </div>`
        )
        .join("")
    : `<div class="muted small">Solo tiene datos manuales. Puedes sumar más impresiones abajo:</div>`;

  list.querySelectorAll("[data-rm-print]").forEach((btn) =>
    btn.addEventListener("click", async () => {
      const res = await api(`orders3d/${encodeURIComponent(existing.id)}/remove-print`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ key: btn.dataset.rmPrint }),
      });
      if (res.ok && res.order) {
        $("#ord-grams").value = res.order.grams;
        $("#ord-hours").value = res.order.print_hours;
        updateOrderLiveCalc();
        renderOrderPrintsBox(res.order);
        loadOrders3D();
        showToast("Impresión quitada del pedido");
      }
    })
  );

  // Fill selector with current Bambulina print + Bambulina catalog
  const opts = [];
  if (state.bambuData?.task_name) {
    opts.push({
      task_name: state.bambuData.task_name,
      grams: Math.round(state.bambuData.weight_g || 0),
      hours: Number((state.bambuData.total_hours || state.bambuData.elapsed_h || 0).toFixed(1)),
      label: `🖨️ Actual: ${state.bambuData.task_name} (${Math.round(state.bambuData.weight_g || 0)}g · ${Number((state.bambuData.total_hours || state.bambuData.elapsed_h || 0).toFixed(1))}h)`,
    });
  }
  try {
    const cat = await api("bambu/catalog");
    if (cat.ok && Array.isArray(cat.items)) {
      cat.items.forEach((it) => {
        opts.push({
          task_name: it.raw_task || it.title,
          grams: it.grams || 0,
          hours: it.hours || 0,
          label: `📦 ${it.title} (${it.grams}g · ${it.hours}h)`,
        });
      });
    }
  } catch (_) {}
  sel.innerHTML =
    `<option value="">+ Sumar otra impresión (Bambulina / Catálogo)...</option>` +
    opts.map((o, i) => `<option value="${i}">${escapeHtml(o.label)}</option>`).join("");
  sel._opts = opts;
}

$("#btn-ord-add-print")?.addEventListener("click", async () => {
  const sel = $("#ord-add-print-sel");
  const idx = sel?.value;
  const ordId = $("#ord-id").value.trim();
  if (idx === "" || !ordId || !sel?._opts?.[Number(idx)]) {
    return showToast("Elige una impresión de la lista");
  }
  const picked = sel._opts[Number(idx)];
  const res = await api("bambu/link-order", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      order_id: ordId,
      task_name: picked.task_name,
      grams: picked.grams,
      print_hours: picked.hours,
    }),
  });
  if (res.ok && res.order) {
    $("#ord-grams").value = res.order.grams;
    $("#ord-hours").value = res.order.print_hours;
    updateOrderLiveCalc();
    renderOrderPrintsBox(res.order);
    loadOrders3D();
    loadBambu();
    showToast(`✅ Sumado (+${picked.grams}g · +${picked.hours}h)`, 3500);
  } else {
    showToast(res.error || "No se pudo sumar la impresión");
  }
});

$("#btn-new-order").addEventListener("click", () => openOrderModal(null));
$("#order-back").addEventListener("click", () => closeModal("order-modal"));
$("#btn-ord-duplicate").addEventListener("click", () => {
  const id = $("#ord-id").value.trim();
  if (id) openOrderModal(id, true);
});

function openExpenseModal(expId = null, asDuplicate = false) {
  const existing = expId ? state.expenses.find((x) => x.id === expId) : null;
  const isEdit = Boolean(existing && !asDuplicate);
  $("#expense-modal-title").textContent = asDuplicate
    ? "🔁 Duplicar gasto"
    : isEdit
      ? "🧵 Editar gasto"
      : "🧵 Nuevo gasto (filamento / material)";
  $("#exp-id").value = isEdit ? existing.id : "";
  $("#exp-title").value = existing ? existing.title : "";
  $("#exp-amount").value = existing ? existing.amount : "";
  $("#exp-grams").value = existing ? (existing.grams || "") : "";
  $("#exp-color").value = existing ? (existing.color || "") : "";
  $("#exp-bambu-code").value = existing ? (existing.bambu_code || "") : "";
  $("#exp-in-stock").checked = existing ? (existing.in_stock !== false) : true;
  $("#exp-notes").value = existing ? (existing.notes || "") : "";
  $("#exp-scan-box").classList.toggle("hidden", isEdit);
  $("#exp-scan-results").classList.add("hidden");
  $("#exp-scan-results").innerHTML = "";
  state.scannedExpenses = [];
  $("#btn-exp-duplicate").classList.toggle("hidden", !isEdit);
  $("#btn-exp-delete").classList.toggle("hidden", !isEdit);
  openModal("expense-modal");
}

$("#btn-new-expense").addEventListener("click", () => openExpenseModal(null));
$("#expense-back").addEventListener("click", () => closeModal("expense-modal"));
$("#btn-exp-duplicate").addEventListener("click", () => {
  const id = $("#exp-id").value.trim();
  if (id) openExpenseModal(id, true);
});

$("#btn-scan-expense").addEventListener("click", () => $("#exp-scan-file").click());

$("#exp-scan-file").addEventListener("change", async () => {
  const file = $("#exp-scan-file").files?.[0];
  if (!file) return;
  const btn = $("#btn-scan-expense");
  const resBox = $("#exp-scan-results");
  btn.disabled = true;
  btn.textContent = "✨ Leyendo captura con IA...";
  try {
    const compressed = await compressImageForAI(file, 1600);
    const fd = new FormData();
    fd.append("photo", compressed, "invoice.jpg");
    const data = await api("ai/scan-expenses", { method: "POST", body: fd });
    const items = (data.ok && data.result && Array.isArray(data.result.items)) ? data.result.items : [];
    if (!items.length) {
      showToast(data.error || "No se detectaron gastos en la captura", 4000);
      return;
    }
    state.scannedExpenses = items;
    resBox.innerHTML =
      items
        .map(
          (it, idx) => `
          <label class="scan-item-row">
            <input type="checkbox" class="scan-exp-chk" data-idx="${idx}" checked />
            <div class="scan-item-info">
              <div class="scan-item-title">${escapeHtml(it.title)}</div>
              <div class="scan-item-sub">${fmtEur(it.amount)}${it.grams ? ` · ${it.grams}g` : ""}${it.notes ? ` · ${escapeHtml(it.notes)}` : ""}</div>
            </div>
          </label>`
        )
        .join("") +
      `<button id="btn-save-scanned-exp" type="button" class="btn btn-primary btn-full">Guardar ${items.length} gasto(s) detectados ✓</button>`;
    resBox.classList.remove("hidden");
    $("#btn-save-scanned-exp").addEventListener("click", async () => {
      const selected = $$(".scan-exp-chk:checked").map((c) => state.scannedExpenses[Number(c.dataset.idx)]).filter(Boolean);
      if (!selected.length) return showToast("Marca al menos un gasto");
      const saveBtn = $("#btn-save-scanned-exp");
      saveBtn.disabled = true;
      saveBtn.textContent = "Guardando...";
      const r = await api("expenses/batch", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ items: selected }),
      });
      if (r.ok) {
        closeModal("expense-modal");
        showToast(`${r.added} gasto(s) guardados de golpe ✓`);
        loadOrders3D();
      } else {
        showToast(r.error || "Error guardando gastos");
        saveBtn.disabled = false;
      }
    });
    showToast(`${items.length} bobina(s)/gasto(s) detectados ✨`);
  } finally {
    btn.disabled = false;
    btn.textContent = "📸 Escanear captura / factura con IA";
    $("#exp-scan-file").value = "";
  }
});

$("#btn-exp-delete").addEventListener("click", async () => {
  const id = $("#exp-id").value.trim();
  if (!id || !confirm("¿Borrar este gasto?")) return;
  await api(`expenses/${encodeURIComponent(id)}`, { method: "DELETE" });
  closeModal("expense-modal");
  showToast("Gasto borrado");
  loadOrders3D();
});

$("#expense-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const id = $("#exp-id").value.trim();
  const payload = {
    title: $("#exp-title").value.trim(),
    amount: Number($("#exp-amount").value || 0),
    grams: Number($("#exp-grams").value || 0),
    color: $("#exp-color").value.trim(),
    bambu_code: $("#exp-bambu-code").value.trim(),
    in_stock: $("#exp-in-stock").checked,
    notes: $("#exp-notes").value.trim(),
  };
  const path = id ? `expenses/${encodeURIComponent(id)}` : "expenses";
  const data = await api(path, {
    method: id ? "PUT" : "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (data.ok) {
    closeModal("expense-modal");
    showToast(id ? "Gasto actualizado ✓" : "Gasto registrado ✓");
    loadOrders3D();
  } else {
    showToast(data.error || "Error guardando gasto");
  }
});

$("#order-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const id = $("#ord-id").value.trim();
  const isWeb = $("#ord-category").value === "web";
  const filSel = $("#ord-filament-type");
  const customFil = filSel?.options[filSel.selectedIndex]?.dataset?.price;
  const payload = {
    category: $("#ord-category").value,
    title: $("#ord-title").value.trim(),
    client: $("#ord-client").value.trim(),
    price: Number($("#ord-price").value || 0),
    grams: isWeb ? 0 : Number($("#ord-grams").value || 0),
    print_hours: isWeb ? 0 : Number($("#ord-hours").value || 0),
    filament_type: isWeb ? "" : (filSel?.value || ""),
    filament_eur_kg: !isWeb && customFil ? Number(customFil) : null,
    labor_minutes: Number($("#ord-labor").value || 0),
    extra_cost: Number($("#ord-extra").value || 0),
    status: $("#ord-status").value,
    paid: $("#ord-paid").checked,
    notes: $("#ord-notes").value.trim(),
  };
  const path = id ? `orders3d/${encodeURIComponent(id)}` : "orders3d";
  const data = await api(path, {
    method: id ? "PUT" : "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (data.ok) {
    closeModal("order-modal");
    showToast(id ? "Registro actualizado ✓" : "Guardado ✓");
    loadOrders3D();
  } else {
    showToast(data.error || "Error guardando");
  }
});

$("#btn-ord-delete").addEventListener("click", async () => {
  const id = $("#ord-id").value.trim();
  if (!id || !confirm("¿Borrar este registro?")) return;
  await api(`orders3d/${encodeURIComponent(id)}`, { method: "DELETE" });
  closeModal("order-modal");
  showToast("Registro borrado");
  loadOrders3D();
});

$("#btn-open-rates").addEventListener("click", () => {
  const r = state.rates3d;
  $("#rate-filament").value = r.filament_eur_kg ?? 11;
  $("#rate-elec").value = r.electricity_eur_h ?? 0.06;
  $("#rate-wear").value = r.wear_eur_h ?? 0.15;
  $("#rate-labor").value = r.labor_eur_h ?? 10;
  $("#rate-pack").value = r.packaging_eur ?? 0.5;
  openModal("rates-modal");
});

$("#rates-back").addEventListener("click", () => closeModal("rates-modal"));

// --- 3D Quote Calculator ---
function updateQuoteCalc() {
  const r = state.rates3d;
  const grams = Number($("#q-grams").value || 0);
  const hours = Number($("#q-hours").value || 0);
  const labor = Number($("#q-labor").value || 0);
  const margin = Number($("#q-margin").value || 0);
  const extra = Number(r.packaging_eur ?? 0.5);
  const cost =
    (grams / 1000) * Number(r.filament_eur_kg || 11) +
    hours * Number(r.electricity_eur_h || 0.06) +
    hours * Number(r.wear_eur_h || 0.15) +
    (labor / 60) * Number(r.labor_eur_h || 10) +
    extra;
  const suggested = Math.max(1, Math.ceil(cost + margin));
  $("#q-cost").textContent = fmtEur(cost);
  $("#q-price").textContent = `${suggested} €`;
  const piece = $("#q-title").value.trim() || "la pieza";
  $("#q-message").value = `¡Hola! El presupuesto para ${piece} impreso en 3D (PLA de alta calidad) sería de ${suggested} €. En 24-48h lo tendrías listo, cualquier cosa me dices 😊`;
  return { cost, suggested, grams, hours, labor, extra };
}

["#q-title", "#q-grams", "#q-hours", "#q-labor", "#q-margin"].forEach((sel) =>
  $(sel).addEventListener("input", updateQuoteCalc)
);

$("#btn-open-quote").addEventListener("click", () => {
  updateQuoteCalc();
  openModal("quote-modal");
});
$("#quote-back").addEventListener("click", () => closeModal("quote-modal"));

$("#btn-q-ai").addEventListener("click", async () => {
  const btn = $("#btn-q-ai");
  const { suggested, hours } = updateQuoteCalc();
  btn.disabled = true;
  btn.textContent = "Redactando...";
  try {
    const data = await api("ai/quote-message", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        title: $("#q-title").value.trim() || "la pieza",
        price: suggested,
        print_hours: hours,
        material: "PLA",
      }),
    });
    if (data.ok && data.text) {
      $("#q-message").value = data.text;
      showToast("Mensaje mejorado con IA ✨");
    }
  } finally {
    btn.disabled = false;
    btn.textContent = "✨ Redactar con IA";
  }
});

$("#btn-q-copy").addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText($("#q-message").value);
    showToast("Presupuesto copiado al portapapeles 📋");
  } catch {
    $("#q-message").select();
    document.execCommand("copy");
    showToast("Presupuesto copiado 📋");
  }
});

$("#btn-q-to-order").addEventListener("click", () => {
  const { suggested, grams, hours, labor, extra } = updateQuoteCalc();
  const title = $("#q-title").value.trim() || "Encargo 3D";
  $("#quote-modal").classList.add("hidden");
  openOrderModal(null);
  $("#ord-title").value = title;
  $("#ord-price").value = suggested;
  $("#ord-grams").value = grams;
  $("#ord-hours").value = hours;
  $("#ord-labor").value = labor;
  $("#ord-extra").value = extra;
  updateOrderLiveCalc();
});

// --- Changelog Modal ---
function renderSimpleMarkdown(md) {
  const lines = String(md || "").split(/\r?\n/);
  let html = "";
  let inList = false;
  for (const raw of lines) {
    const line = raw.trim();
    if (!line || line.startsWith("# ")) continue;
    if (line.startsWith("## ")) {
      if (inList) { html += "</ul>"; inList = false; }
      html += `<h2>Versión ${escapeHtml(line.slice(3))}</h2>`;
    } else if (line.startsWith("- ")) {
      if (!inList) { html += "<ul>"; inList = true; }
      const item = escapeHtml(line.slice(2)).replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>").replace(/`(.+?)`/g, "<code>$1</code>");
      html += `<li>${item}</li>`;
    }
  }
  if (inList) html += "</ul>";
  return html || "<p class='muted'>Sin novedades registradas.</p>";
}

$("#btn-version").addEventListener("click", async () => {
  $("#changelog-body").innerHTML = `<div class="empty">Cargando novedades...</div>`;
  openModal("changelog-modal");
  const data = await api("changelog");
  $("#changelog-body").innerHTML = renderSimpleMarkdown(data.markdown || "");
});
$("#changelog-back").addEventListener("click", () => closeModal("changelog-modal"));

// --- Espía de Precio de Mercado ---
async function checkMarketPrice(query, boxEl, btnEl) {
  const q = String(query || "").trim();
  if (!q) return showToast("Escribe primero un título para buscar competencia");
  const orig = btnEl.textContent;
  btnEl.disabled = true;
  btnEl.textContent = "Buscando en Wallapop...";
  try {
    const data = await api(`market-price?q=${encodeURIComponent(q)}`);
    if (!data.ok || !data.count) {
      boxEl.innerHTML = `<div class="muted">No se encontraron anuncios similares para «${escapeHtml(q)}».</div>`;
      boxEl.classList.remove("hidden");
      return;
    }
    const compsHtml = (data.competitors || [])
      .map(
        (c) => `
        <a class="market-comp" href="${escapeHtml(c.url || "#")}" target="_blank" rel="noopener">
          <span>${escapeHtml(c.title)}${c.city ? ` (${escapeHtml(c.city)})` : ""}</span>
          <strong>${fmtEur(c.price)}</strong>
        </a>`
      )
      .join("");
    boxEl.innerHTML = `
      <div class="market-stats">
        <div class="market-stat"><strong>${fmtEur(data.min_price)}</strong><span>Mínimo</span></div>
        <div class="market-stat"><strong>${fmtEur(data.median_price)}</strong><span>Mediana</span></div>
        <div class="market-stat"><strong>${fmtEur(data.max_price)}</strong><span>Máximo</span></div>
      </div>
      <div class="muted small">${data.count} anuncios similares analizados en Wallapop España:</div>
      <div>${compsHtml}</div>`;
    boxEl.classList.remove("hidden");
  } finally {
    btnEl.disabled = false;
    btnEl.textContent = orig;
  }
}

$("#btn-edit-market").addEventListener("click", () =>
  checkMarketPrice($("#edit-title").value, $("#edit-market-box"), $("#btn-edit-market"))
);
$("#btn-pub-market").addEventListener("click", () =>
  checkMarketPrice($("#pub-title").value, $("#pub-market-box"), $("#btn-pub-market"))
);

// --- Panel Empresarial (Ventas / Trimestres / CRM / Reputación) ---
let activeBizTab = "sales";

async function renderBusinessTab(tab) {
  activeBizTab = tab;
  $$("#biz-tabs .pill").forEach((p) => p.classList.toggle("active", p.dataset.biz === tab));
  const body = $("#biz-body");
  if (tab === "sales") {
    body.innerHTML = `<div class="empty">Cargando ventas de Wallapop...</div>`;
    const data = await api("sales");
    if (!data.ok) {
      body.innerHTML = `<div class="empty">${escapeHtml(data.error || "Error cargando ventas")}</div>`;
      return;
    }
    const ongoing = data.ongoing || [];
    const completed = data.completed || [];
    const renderTx = (tx, isDone) => {
      const details = (tx.details || [])
        .map((d) => `${d.title ? `${d.title}: ` : ""}${d.description}`)
        .join(" · ");
      const numMatch = String(tx.price || "").replace(",", ".").match(/[\d.]+/);
      const numPrice = numMatch ? Number(numMatch[0]) : 0;
      const inpostUrl = tx.request_id
        ? `https://es.wallapop.com/app/chat/map/delivery?method=dropoff&mode=info&requestId=${encodeURIComponent(tx.request_id)}`
        : "https://www.inpost.es/";
      const shipActions = !isDone
        ? `<div class="sched-actions" style="flex-wrap:wrap;">
             <button type="button" class="btn btn-primary" data-tx-label="${escapeHtml(tx.request_id || tx.id || "")}">🏷️ Etiqueta</button>
             <a class="btn btn-secondary" style="text-decoration:none;" href="${escapeHtml(inpostUrl)}" target="_blank" rel="noopener">📍 Punto entrega ↗</a>
             <button type="button" class="btn btn-secondary" data-tx-title="${escapeHtml(tx.title || "Venta Wallapop")}" data-tx-buyer="${escapeHtml(tx.buyer || "")}" data-tx-price="${numPrice}" data-tx-done="0">+ Pedido 3D</button>
           </div>`
        : `<button type="button" class="btn btn-secondary btn-compact" data-tx-title="${escapeHtml(tx.title || "Venta Wallapop")}" data-tx-buyer="${escapeHtml(tx.buyer || "")}" data-tx-price="${numPrice}" data-tx-done="1">+ Pasar al Dashboard</button>`;
      return `
        <div class="biz-card">
          <div class="biz-card-top">
            <span class="biz-card-title">${escapeHtml(tx.title || "Venta")}</span>
            <strong class="accent-txt">${escapeHtml(tx.price || "")}</strong>
          </div>
          <div class="biz-card-sub">
            ${tx.buyer ? `<strong>👤 ${escapeHtml(tx.buyer)}</strong> · ` : ""}${escapeHtml(tx.detail || "")}${tx.counter ? ` · <span style="color:#ffad5c;font-weight:700;">${escapeHtml(tx.counter)}</span>` : ""}
            ${tx.shipping_code ? `<br/>📦 Código envío: <strong>${escapeHtml(tx.shipping_code)}</strong>` : ""}
            ${details ? `<br/>${escapeHtml(details)}` : ""}
          </div>
          ${shipActions}
        </div>`;
    };
    body.innerHTML =
      `<h4 style="margin:4px 0 0;">🚚 En curso (${ongoing.length})</h4>` +
      (ongoing.length ? ongoing.map((t) => renderTx(t, false)).join("") : `<div class="muted small">Sin ventas en curso.</div>`) +
      `<h4 style="margin:12px 0 0;">✅ Completadas (${completed.length})</h4>` +
      (completed.length ? completed.slice(0, 15).map((t) => renderTx(t, true)).join("") : `<div class="muted small">Sin ventas completadas todavía.</div>`);
    $$("[data-tx-label]").forEach((btn) =>
      btn.addEventListener("click", () => {
        const rid = btn.dataset.txLabel;
        const tx = ongoing.find((x) => String(x.request_id || x.id) === String(rid));
        if (tx) openSaleLabelModal(tx);
      })
    );
    $$("[data-tx-title]").forEach((btn) =>
      btn.addEventListener("click", () => {
        const isDone = btn.dataset.txDone === "1";
        closeModal("business-modal");
        openOrderModal(null);
        $("#ord-title").value = btn.dataset.txTitle;
        $("#ord-client").value = btn.dataset.txBuyer || "";
        $("#ord-price").value = Number(btn.dataset.txPrice || 0);
        $("#ord-status").value = isDone ? "delivered" : "queued";
        $("#ord-paid").checked = isDone;
        updateOrderLiveCalc();
      })
    );
    return;
  }

  if (tab === "queue") {
    body.innerHTML = `<div class="empty">Cargando publicaciones programadas...</div>`;
    const [igData, wpData] = await Promise.all([api("instagram/scheduled"), api("scheduled")]);
    const igJobs = (igData.ok && igData.jobs) || [];
    const wpJobs = (wpData.ok && wpData.jobs) || [];
    const renderJob = (j, kind) => {
      const badge = j.status === "pending" ? "⏳ Pendiente" : j.status === "published" ? "✅ Publicado" : "❌ Error";
      const ico = kind === "ig" ? (j.format === "story" ? "📲 IG Story" : "📱 IG Post") : "📦 Wallapop";
      return `
        <div class="log-row">
          <div><strong>${escapeHtml(badge)}</strong> · ${ico} · ${escapeHtml(j.title)}</div>
          <div class="muted">Programado: ${escapeHtml((j.publish_at || "").replace("T", " "))}</div>
          ${j.result_message ? `<div class="${j.status === "published" ? "log-reply" : "log-warn"}">${escapeHtml(j.result_message)}</div>` : ""}
          <div class="sched-actions">
            ${j.status === "pending" ? `<button type="button" class="btn btn-primary" data-q-run="${kind}:${escapeHtml(j.id)}">Publicar ya</button>` : ""}
            <button type="button" class="btn btn-danger" data-q-del="${kind}:${escapeHtml(j.id)}">${j.status === "pending" ? "Cancelar" : "Quitar"}</button>
          </div>
        </div>`;
    };
    body.innerHTML =
      `<h4 style="margin:4px 0 0;">📱 Instagram (${igJobs.length})</h4>` +
      (igJobs.length ? igJobs.map((j) => renderJob(j, "ig")).join("") : `<div class="muted small">Sin publicaciones de Instagram programadas.</div>`) +
      `<h4 style="margin:12px 0 0;">📦 Wallapop (${wpJobs.length})</h4>` +
      (wpJobs.length ? wpJobs.map((j) => renderJob(j, "wp")).join("") : `<div class="muted small">Sin anuncios de Wallapop programados.</div>`);
    $$("[data-q-del]").forEach((b) =>
      b.addEventListener("click", async () => {
        const [kind, id] = b.dataset.qDel.split(":");
        await api(kind === "ig" ? `instagram/scheduled/${encodeURIComponent(id)}` : `scheduled/${encodeURIComponent(id)}`, { method: "DELETE" });
        showToast("Eliminado de la cola ✓");
        renderBusinessTab("queue");
      })
    );
    $$("[data-q-run]").forEach((b) =>
      b.addEventListener("click", async () => {
        const [kind, id] = b.dataset.qRun.split(":");
        b.disabled = true;
        b.textContent = "Publicando...";
        const res = await api(kind === "ig" ? `instagram/scheduled/${encodeURIComponent(id)}/run` : `scheduled/${encodeURIComponent(id)}/run`, { method: "POST" });
        showToast(res.message || res.error || "Completado", 4500);
        renderBusinessTab("queue");
      })
    );
    return;
  }

  if (tab === "quarters") {
    const year = new Date().getFullYear();
    const qs = [0, 1, 2, 3].map((i) => ({ label: `T${i + 1} ${year}`, r3d: 0, rweb: 0, cost: 0 }));
    state.orders3d.forEach((o) => {
      if (o.status !== "delivered") return;
      const d = new Date(o.created_at || o.updated_at || Date.now());
      if (d.getFullYear() !== year) return;
      const q = qs[Math.floor(d.getMonth() / 3)];
      if ((o.category || "3d") === "web") q.rweb += Number(o.price || 0);
      else q.r3d += Number(o.price || 0);
      q.cost += Number(o.total_cost || 0);
    });
    state.expenses.forEach((e) => {
      const d = new Date(e.created_at || e.updated_at || Date.now());
      if (d.getFullYear() !== year) return;
      qs[Math.floor(d.getMonth() / 3)].cost += Number(e.amount || 0);
    });
    body.innerHTML =
      `<div class="muted small">Resumen trimestral orientativo del año ${year} (pedidos entregados + gastos de bobinas).</div>` +
      `<div class="quarter-grid">` +
      qs
        .map((q) => {
          const rev = q.r3d + q.rweb;
          const net = rev - q.cost;
          return `
            <div class="quarter-card">
              <h4>${q.label}</h4>
              <div class="quarter-net ${net < 0 ? "neg" : ""}">${net >= 0 ? "+" : ""}${fmtEur(net)}</div>
              <div class="quarter-row"><span>3D</span><strong>${fmtEur(q.r3d)}</strong></div>
              <div class="quarter-row"><span>Web</span><strong>${fmtEur(q.rweb)}</strong></div>
              <div class="quarter-row"><span>Gastos</span><strong>-${fmtEur(q.cost)}</strong></div>
            </div>`;
        })
        .join("") +
      `</div>`;
    return;
  }

  if (tab === "crm") {
    const map = new Map();
    state.orders3d.forEach((o) => {
      const rawName = String(o.client || "").trim();
      if (!rawName || o.status === "cancelled") return;
      const key = rawName.toLowerCase();
      if (!map.has(key)) {
        map.set(key, { name: rawName, count: 0, spent: 0, profit: 0, lastTitle: o.title, lastTs: 0 });
      }
      const c = map.get(key);
      c.count += 1;
      c.spent += Number(o.price || 0);
      c.profit += Number(o.profit || 0);
      const ts = o.created_at || o.updated_at || 0;
      if (ts >= c.lastTs) {
        c.lastTs = ts;
        c.lastTitle = o.title;
      }
    });
    const clients = Array.from(map.values()).sort((a, b) => b.spent - a.spent);
    if (!clients.length) {
      body.innerHTML = `<div class="empty">Añade el nombre del cliente en tus pedidos para construir tu lista de clientes recurrentes.</div>`;
      return;
    }
    body.innerHTML = clients
      .map(
        (c) => `
        <div class="biz-card">
          <div class="biz-card-top">
            <span class="biz-card-title">👤 ${escapeHtml(c.name)} ${c.count > 1 ? `<span class="ord-badge delivered">${c.count} pedidos</span>` : ""}</span>
            <strong class="accent-txt">${fmtEur(c.spent)}</strong>
          </div>
          <div class="biz-card-sub">Beneficio: ${fmtEur(c.profit)} · Último: ${escapeHtml(c.lastTitle)}</div>
        </div>`
      )
      .join("");
    return;
  }

  if (tab === "reputation") {
    body.innerHTML = `<div class="empty">Cargando tu reputación en Wallapop...</div>`;
    const data = await api("reputation");
    if (!data.ok) {
      body.innerHTML = `<div class="empty">${escapeHtml(data.error || "Error cargando reputación")}</div>`;
      return;
    }
    const avgTxt = data.rating_average != null ? `⭐ ${data.rating_average}` : "—";
    const revs = (data.reviews || [])
      .map(
        (r) => `
        <div class="biz-card">
          <div class="biz-card-top">
            <span class="biz-card-title">${escapeHtml(r.user_name)}</span>
            <span class="rating-pill">⭐ ${escapeHtml(r.rating)}</span>
          </div>
          ${r.item_title ? `<div class="muted small">${escapeHtml(r.item_title)}</div>` : ""}
          <div class="biz-card-sub">${escapeHtml(r.comments || "Sin comentario")}</div>
        </div>`
      )
      .join("");
    body.innerHTML = `
      <div class="market-stats">
        <div class="market-stat"><strong>${avgTxt}</strong><span>Valoración</span></div>
        <div class="market-stat"><strong>${data.reviews_count || 0}</strong><span>Reseñas</span></div>
        <div class="market-stat"><strong>${data.sales_count || 0}</strong><span>Ventas</span></div>
      </div>
      ${revs || `<div class="muted small">Sin reseñas recientes.</div>`}`;
    return;
  }

  if (tab === "card") {
    const saved = JSON.parse(localStorage.getItem("wp_qr_card_cfg") || "{}");
    const defaultWp = saved.wpUrl || (state.userHash ? `https://es.wallapop.com/user/${state.userHash}` : "https://es.wallapop.com");
    const defaultIg = saved.igHandle || "";
    const defaultCode = saved.code || "3D10";
    const defaultDisc = saved.discount || "10% DTO.";
    body.innerHTML = `
      <div class="muted small">Diseña tu tarjeta de agradecimiento para meter dentro de cada paquete de Wallapop y conseguir pedidos repetidos con descuento.</div>
      <label class="field">
        <span>Enlace a tu perfil de Wallapop</span>
        <input id="qr-wp-url" type="text" value="${escapeHtml(defaultWp)}" placeholder="https://es.wallapop.com/user/..." />
      </label>
      <div class="row-2">
        <label class="field">
          <span>Instagram (opcional)</span>
          <input id="qr-ig-handle" type="text" value="${escapeHtml(defaultIg)}" placeholder="@fabricadoen3d" />
        </label>
        <label class="field">
          <span>Código descuento</span>
          <input id="qr-code" type="text" value="${escapeHtml(defaultCode)}" placeholder="3D10" />
        </label>
      </div>
      <label class="field">
        <span>Texto de la oferta</span>
        <input id="qr-discount" type="text" value="${escapeHtml(defaultDisc)}" placeholder="10% DTO." />
      </label>
      <div id="qr-live-preview"></div>
      <button id="btn-print-qr-cards" type="button" class="btn btn-primary btn-full">🖨️ Imprimir hoja A4 (4 tarjetas recortables)</button>
    `;

    const buildCardHtml = () => {
      const wpUrl = $("#qr-wp-url").value.trim() || "https://es.wallapop.com";
      const igRaw = $("#qr-ig-handle").value.trim().replace(/^@/, "");
      const code = $("#qr-code").value.trim() || "3D10";
      const disc = $("#qr-discount").value.trim() || "10% DTO.";
      localStorage.setItem("wp_qr_card_cfg", JSON.stringify({ wpUrl, igHandle: igRaw ? `@${igRaw}` : "", code, discount: disc }));
      const qrWp = `https://api.qrserver.com/v1/create-qr-code/?size=200x200&data=${encodeURIComponent(wpUrl)}`;
      const qrIg = igRaw
        ? `https://api.qrserver.com/v1/create-qr-code/?size=200x200&data=${encodeURIComponent(`https://instagram.com/${igRaw}`)}`
        : "";
      return `
        <div class="qr-card-preview">
          <img class="qr-brand" src="${window.location.origin}${window.location.pathname.replace(/\/[^/]*$/, "/")}static/app-icon.png?v=1.6.1" alt="SBFORMA" />
          <h3>¡Gracias por tu compra! ✨</h3>
          <p>Si te ha gustado tu pedido, agradeceríamos muchísimo tus <strong>5 estrellas ⭐</strong> en Wallapop.<br/>¡También hacemos piezas y regalos <strong>3D a medida</strong>!</p>
          <div class="qr-coupon-pill">${escapeHtml(disc)} en tu próximo pedido · Código: ${escapeHtml(code)}</div>
          <div class="qr-row">
            <div class="qr-item"><img src="${qrWp}" alt="QR Wallapop" /><span>Mi perfil Wallapop</span></div>
            ${qrIg ? `<div class="qr-item"><img src="${qrIg}" alt="QR Instagram" /><span>@${escapeHtml(igRaw)}</span></div>` : ""}
          </div>
        </div>`;
    };

    const refreshPreview = () => {
      $("#qr-live-preview").innerHTML = buildCardHtml();
    };
    ["#qr-wp-url", "#qr-ig-handle", "#qr-code", "#qr-discount"].forEach((s) =>
      $(s).addEventListener("input", refreshPreview)
    );
    refreshPreview();

    $("#btn-print-qr-cards").addEventListener("click", () => {
      const card = buildCardHtml();
      const win = window.open("", "_blank");
      if (!win) return showToast("Permite ventanas emergentes para imprimir", 4000);
      win.document.write(`<!doctype html><html lang="es"><head><meta charset="utf-8"/><title>Tarjetas SBFORMA</title>
        <style>
          @page { size: A4; margin: 10mm; }
          body { margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: #fff; }
          .sheet { display: grid; grid-template-columns: 1fr 1fr; gap: 10mm; }
          .qr-card-preview { border: 1.5px dashed #13c1ac; border-radius: 12px; padding: 14px; text-align: center; display: flex; flex-direction: column; align-items: center; gap: 7px; page-break-inside: avoid; }
          .qr-brand { width: 42px; height: 42px; border-radius: 8px; }
          h3 { margin: 0; font-size: 16px; color: #0b1116; }
          p { margin: 0; font-size: 12px; color: #374151; line-height: 1.35; }
          .qr-coupon-pill { background: #0b1116; color: #13c1ac; font-weight: 800; font-size: 12px; padding: 5px 12px; border-radius: 999px; -webkit-print-color-adjust: exact; print-color-adjust: exact; }
          .qr-row { display: flex; justify-content: space-around; gap: 16mm; width: 100%; margin-top: 6px; padding: 0 4mm; box-sizing: border-box; }
          .qr-item { display: flex; flex-direction: column; align-items: center; gap: 3px; font-size: 10px; font-weight: 700; color: #1f2937; }
          .qr-item img { width: 86px; height: 86px; border: 1px solid #d1d5db; border-radius: 6px; padding: 6px; background: #fff; }
        </style></head><body><div class="sheet">${card}${card}${card}${card}</div>
        <script>window.onload = () => setTimeout(() => window.print(), 500);<\/script></body></html>`);
      win.document.close();
    });
  }
}

// --- Instagram Post / Story Generator & Scheduler ---
async function loadIgScheduled() {
  const data = await api("instagram/scheduled");
  const card = $("#ig-scheduled-card");
  if (!data.ok || !data.jobs || !data.jobs.length) {
    card.classList.add("hidden");
    return;
  }
  card.classList.remove("hidden");
  $("#ig-scheduled-list").innerHTML = data.jobs
    .map((j) => {
      const badge =
        j.status === "pending" ? "⏳ Pendiente" : j.status === "published" ? "✅ Publicado" : "❌ Error";
      const fmtLbl = j.format === "story" ? "Story" : "Post";
      return `
        <div class="log-row">
          <div><strong>${escapeHtml(badge)}</strong> · ${fmtLbl}: ${escapeHtml(j.title)}</div>
          <div class="muted">Hora: ${escapeHtml((j.publish_at || "").replace("T", " "))}</div>
          ${j.result_message ? `<div class="${j.status === "published" ? "log-reply" : "log-warn"}">${escapeHtml(j.result_message)}</div>` : ""}
          <div class="sched-actions">
            ${j.status === "pending" ? `<button type="button" class="btn btn-primary" data-ig-run="${escapeHtml(j.id)}">Publicar ya</button>` : ""}
            <button type="button" class="btn btn-danger" data-ig-del="${escapeHtml(j.id)}">${j.status === "pending" ? "Cancelar" : "Quitar"}</button>
          </div>
        </div>`;
    })
    .join("");
  $$("[data-ig-del]").forEach((b) =>
    b.addEventListener("click", async () => {
      await api(`instagram/scheduled/${encodeURIComponent(b.dataset.igDel)}`, { method: "DELETE" });
      showToast("Eliminado de la cola de Instagram");
      loadIgScheduled();
    })
  );
  $$("[data-ig-run]").forEach((b) =>
    b.addEventListener("click", async () => {
      b.disabled = true;
      b.textContent = "Publicando...";
      const res = await api(`instagram/scheduled/${encodeURIComponent(b.dataset.igRun)}/run`, { method: "POST" });
      showToast(res.message || res.error || "Completado", 4500);
      loadIgScheduled();
    })
  );
}

$("#btn-edit-ig").addEventListener("click", () => {
  if (!state.activeItem) return;
  $("#ig-preview-wrap").classList.add("hidden");
  $("#ig-schedule-at").value = "";
  $("#ig-best-time-reason").classList.add("hidden");
  state.igFile = null;
  state.igUrl = "";
  state.igB64 = "";
  openModal("ig-modal");
  loadIgScheduled();
});
$("#ig-back").addEventListener("click", () => closeModal("ig-modal"));

$("#btn-ig-best-time").addEventListener("click", async () => {
  const btn = $("#btn-ig-best-time");
  btn.disabled = true;
  btn.textContent = "Calculando...";
  try {
    const data = await api("instagram/best-time", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        title: $("#edit-title").value || state.activeItem?.title || "producto 3D",
        format: state.igFormat,
      }),
    });
    if (data.ok && data.result && data.result.publish_at) {
      $("#ig-schedule-at").value = data.result.publish_at.slice(0, 16);
      const r = $("#ig-best-time-reason");
      r.textContent = `✨ ${data.result.reason || "Hora óptima sugerida por IA para Instagram"}`;
      r.classList.remove("hidden");
      showToast("Mejor hora para Instagram sugerida ✨");
    } else {
      showToast(data.error || "No se pudo sugerir hora");
    }
  } finally {
    btn.disabled = false;
    btn.textContent = "✨ Mejor hora IA";
  }
});

$("#btn-ig-schedule").addEventListener("click", async () => {
  if (!state.igB64) return showToast("Genera primero una foto arriba");
  const at = $("#ig-schedule-at").value;
  if (!at) return showToast("Elige fecha y hora o pulsa ✨ Mejor hora IA");
  const btn = $("#btn-ig-schedule");
  btn.disabled = true;
  btn.textContent = "Programando...";
  try {
    const res = await api("instagram/scheduled", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        image_b64: state.igB64,
        caption: $("#ig-caption").value,
        format: state.igFormat,
        title: $("#edit-title").value || state.activeItem?.title || "SBFORMA",
        publish_at: at,
      }),
    });
    if (res.ok) {
      showToast(`📅 Programado en Instagram para ${at.replace("T", " ")} ✓`, 4500);
      loadIgScheduled();
    } else {
      showToast(res.error || "Error al programar en Instagram", 4500);
    }
  } finally {
    btn.disabled = false;
    btn.textContent = "📅 Programar en Instagram";
  }
});

async function generateIgContent(format, btnEl) {
  if (!state.activeItem) return;
  const orig = btnEl.textContent;
  $("#btn-ig-gen-feed").disabled = true;
  $("#btn-ig-gen-story").disabled = true;
  btnEl.textContent = "🍌 Creando foto + texto...";
  try {
    const coverUrl = state.editPhotos[0]?.big_url || state.activeItem.image_url || "";
    const data = await api("ai/instagram-post", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        title: $("#edit-title").value || state.activeItem.title,
        price: $("#edit-price").value || state.activeItem.price,
        description: $("#edit-description").value || state.activeItem.description,
        image_url: coverUrl,
        format,
        watermark: Boolean($("#edit-nb-watermark")?.checked),
      }),
    });
    if (data.ok) {
      state.igFormat = format;
      state.igB64 = data.image_b64 || "";
      $("#ig-caption").value = data.caption || "";
      if (data.image_b64) {
        const mime = data.mime_type || "image/jpeg";
        const bin = atob(data.image_b64);
        const bytes = new Uint8Array(bin.length);
        for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
        state.igFile = new File([bytes], `SBFORMA_${format}.jpg`, { type: mime });
        state.igUrl = URL.createObjectURL(state.igFile);
        $("#ig-preview-img").src = state.igUrl;
        $("#ig-preview-img").classList.remove("hidden");
      } else {
        $("#ig-preview-img").classList.add("hidden");
      }
      $("#ig-preview-wrap").classList.remove("hidden");
      showToast("¡Listo para publicar en Instagram! 📱✨");
    } else {
      showToast(data.error || "Error generando contenido para Instagram", 4500);
    }
  } finally {
    $("#btn-ig-gen-feed").disabled = false;
    $("#btn-ig-gen-story").disabled = false;
    btnEl.textContent = orig;
  }
}

$("#btn-ig-gen-feed").addEventListener("click", () => generateIgContent("feed", $("#btn-ig-gen-feed")));
$("#btn-ig-gen-story").addEventListener("click", () => generateIgContent("story", $("#btn-ig-gen-story")));

$("#btn-ig-publish-auto").addEventListener("click", async () => {
  if (!state.igB64) return showToast("Genera primero una foto arriba");
  const label = state.igFormat === "story" ? "Story" : "Post de Feed";
  if (!confirm(`¿Publicar automáticamente este ${label} en tu Instagram ahora?`)) return;
  const btn = $("#btn-ig-publish-auto");
  btn.disabled = true;
  btn.textContent = "🚀 Subiendo a Instagram...";
  try {
    const res = await api("instagram/publish", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        image_b64: state.igB64,
        caption: $("#ig-caption").value,
        format: state.igFormat,
      }),
    });
    if (res.ok) {
      showToast(res.message || "¡Publicado automáticamente en tu Instagram! 🚀📱", 5000);
      closeModal("ig-modal");
    } else {
      showToast(res.error || "No se pudo publicar en Instagram", 6000);
    }
  } finally {
    btn.disabled = false;
    btn.textContent = "🚀 Publicar automático en Instagram";
  }
});

$("#btn-ig-copy").addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText($("#ig-caption").value);
    showToast("Texto y hashtags copiados 📋");
  } catch {
    $("#ig-caption").select();
    document.execCommand("copy");
    showToast("Texto copiado 📋");
  }
});

$("#btn-ig-share").addEventListener("click", async () => {
  const text = $("#ig-caption").value;
  try { await navigator.clipboard.writeText(text); } catch (_) {}
  if (navigator.share && state.igFile && navigator.canShare && navigator.canShare({ files: [state.igFile] })) {
    try {
      await navigator.share({ files: [state.igFile], title: "SBFORMA", text });
      return;
    } catch (_) {}
  }
  if (state.igUrl) {
    const a = document.createElement("a");
    a.href = state.igUrl;
    a.download = state.igFile?.name || "SBFORMA_IG.jpg";
    a.click();
    showToast("Foto descargada y texto copiado al portapapeles 📋");
  }
});

$("#btn-open-business").addEventListener("click", () => {
  openModal("business-modal");
  renderBusinessTab(activeBizTab);
});
$("#btn-open-reviews")?.addEventListener("click", () => {
  openModal("business-modal");
  renderBusinessTab("reputation");
});
$("#business-back").addEventListener("click", () => closeModal("business-modal"));
$$("#biz-tabs .pill").forEach((p) =>
  p.addEventListener("click", () => renderBusinessTab(p.dataset.biz))
);

$("#rates-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const data = await api("orders3d/rates", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      filament_eur_kg: Number($("#rate-filament").value || 0),
      electricity_eur_h: Number($("#rate-elec").value || 0),
      wear_eur_h: Number($("#rate-wear").value || 0),
      labor_eur_h: Number($("#rate-labor").value || 0),
      packaging_eur: Number($("#rate-pack").value || 0),
    }),
  });
  if (data.ok) {
    state.rates3d = data.rates;
    updatePublishGramsPreview();
    closeModal("rates-modal");
    showToast("Tarifas de coste actualizadas ✓");
    loadOrders3D();
  }
});

async function loadUptime() {
  const card = $("#dash-uptime-card");
  if (!card) return;
  try {
    const data = await api("uptime");
    if (!data.ok || !data.monitors || !data.monitors.length) {
      card.classList.add("hidden");
      return;
    }
    const down = data.down_count || 0;
    card.classList.remove("hidden", "uptime-ok", "uptime-down");
    card.classList.add(down > 0 ? "uptime-down" : "uptime-ok");
    const headerTxt = down > 0
      ? `🔴 ¡Alerta! ${down} web${down > 1 ? "s" : ""} caída${down > 1 ? "s" : ""}`
      : `🟢 Todas tus webs OK (${data.up_count}/${data.total})`;
    const rows = data.monitors.map((m) => {
      const isUp = m.status === "up";
      const isDown = m.status === "down";
      const cls = isUp ? "up" : isDown ? "down" : "other";
      const label = isUp ? "OK" : isDown ? "CAÍDA" : m.status.toUpperCase();
      const ms = m.response_ms != null ? `${m.response_ms} ms` : "";
      const ssl = m.cert_days != null ? `🔒 ${m.cert_days}d` : "";
      return `
        <div class="uptime-row ${isDown ? "is-down" : ""}">
          <div class="uptime-left">
            <span class="uptime-dot ${cls}"></span>
            <span class="uptime-name">${escapeHtml(m.name)}</span>
          </div>
          <div class="uptime-meta">
            ${ms ? `<span>${escapeHtml(ms)}</span>` : ""}
            ${ssl ? `<span>${escapeHtml(ssl)}</span>` : ""}
            <span class="uptime-pill ${cls}">${escapeHtml(label)}</span>
          </div>
        </div>
      `;
    }).join("");
    card.innerHTML = `
      <div class="uptime-head">
        <div class="uptime-title">${headerTxt}</div>
        <a href="https://status.crgstudio.es" target="_blank" rel="noopener" class="uptime-link">Uptime ↗</a>
      </div>
      <div class="uptime-grid">${rows}</div>
    `;
  } catch (_) {}
}

async function loadBambu(showCam = false) {
  const card = $("#dash-bambu-card");
  if (!card) return;
  try {
    const data = await api("bambu");
    if (!data.ok || !data.available) {
      card.classList.add("hidden");
      return;
    }
    state.bambuData = data;
    const isErr = Boolean(data.print_error || data.hms_error);
    const isPrinting = ["printing", "running", "prepare"].includes(data.print_status) || data.state === "printing";
    const statusLabel = isErr
      ? "🚨 ERROR"
      : isPrinting
        ? `Imprimiendo ${data.progress}%`
        : data.online
          ? "En espera"
          : "Desconectada";
    const pillCls = isErr ? "down" : isPrinting ? "up" : "other";
    card.classList.remove("hidden", "bambu-err");
    if (isErr) card.classList.add("bambu-err");

    const remTxt = data.remaining_h > 0 ? `⏱️ ${data.remaining_h}h rest.` : "";
    const layerTxt = data.layer_total > 0 ? `Capas ${data.layer_current}/${data.layer_total}` : "";
    const weightTxt = data.weight_g > 0 ? `🧵 ${Math.round(data.weight_g)}g` : "";
    const tempTxt = data.nozzle_temp != null ? `🔥 ${Math.round(data.nozzle_temp)}° / ${Math.round(data.bed_temp || 0)}°` : "";

    const amsHtml = (data.ams_trays || [])
      .map((t) => `
        <div class="ams-pill ${t.active ? "active" : ""}" title="Bandeja ${t.slot}: ${escapeHtml(t.name)} ${escapeHtml(t.color_name || "")}">
          <span class="ams-dot" style="background:${escapeHtml(t.color || "#4b5563")}"></span>
          <span class="ams-txt"><strong>#${t.slot}</strong> ${escapeHtml(t.color_name || t.name || "Vacía")}${t.active ? " ●" : ""}</span>
        </div>`)
      .join("");

    const camTs = Date.now();
    const camHtml = showCam
      ? `<div class="bambu-cam-wrap"><img src="./api/bambu/image?kind=camera&t=${camTs}" alt="Cámara Bambulina" onerror="this.src='./api/bambu/image?kind=cover&t=${camTs}'" /></div>`
      : "";

    const linked = data.linked_order || null;
    const linkedHtml = linked
      ? `<div class="bambu-linked-strip">
           <div style="min-width:0;">
             <strong>👤 Para: ${escapeHtml(linked.client || linked.title)}</strong>
             <div class="muted small">Venta: ${fmtEur(linked.price)} · Coste: ${fmtEur(linked.total_cost)} · <strong class="accent-txt">Beneficio: ${linked.profit >= 0 ? "+" : ""}${fmtEur(linked.profit)}</strong></div>
           </div>
           <div style="display:flex;gap:5px;flex-shrink:0;">
             <button type="button" id="btn-bambu-notify-buyer" class="btn btn-primary" style="padding:5px 8px;font-size:11px;" title="Avisar al comprador en Wallapop">📲 Avisar</button>
             <button type="button" id="btn-bambu-link" class="btn btn-secondary" style="padding:5px 8px;font-size:11px;">✏️</button>
           </div>
         </div>`
      : "";

    card.innerHTML = `
      <div class="bambu-head">
        <div class="bambu-title">🖨️ Bambulina A1 <span class="uptime-pill ${pillCls}">${escapeHtml(statusLabel)}</span></div>
        <div class="bambu-actions">
          ${data.camera_entity || data.cover_entity ? `<button type="button" id="btn-bambu-cam" class="btn btn-secondary">${showCam ? "Ocultar" : "📷 Cámara"}</button>` : ""}
          ${data.task_name && !linked ? `<button type="button" id="btn-bambu-link" class="btn btn-primary">👤 ¿De quién es?</button>` : ""}
        </div>
      </div>
      ${data.task_name ? `<div class="bambu-task">📦 ${escapeHtml(data.task_name)}</div>` : ""}
      ${linkedHtml}
      <div class="bambu-meta">
        ${[layerTxt, remTxt, weightTxt, tempTxt].filter(Boolean).map((x) => `<span>${escapeHtml(x)}</span>`).join("")}
      </div>
      ${isPrinting ? `<div class="bambu-prog-wrap"><div class="bambu-prog-fill" style="width:${Math.min(100, Math.max(0, data.progress || 0))}%"></div></div>` : ""}
      ${amsHtml ? `<div class="bambu-ams-grid">${amsHtml}</div>` : ""}
      ${camHtml}
    `;

    $("#btn-bambu-cam")?.addEventListener("click", () => loadBambu(!showCam));
    $("#btn-bambu-link")?.addEventListener("click", () => openBambuLinkModal(data));
    $("#btn-bambu-notify-buyer")?.addEventListener("click", () => notifyBuyerFromOrder(linked));
  } catch (_) {}
}

let haPowerPeriod = "day";
let haHealthCache = null;

function renderHaHealth() {
  const card = $("#dash-ha-health-card");
  const data = haHealthCache;
  if (!card || !data || !data.ok || !data.available) {
    if (card) card.classList.add("hidden");
    return;
  }
  const parts = [];
  if (data.bambu_power) {
    const p = data.bambu_power;
    const cur = p[haPowerPeriod] || p.day || { kwh: 0, eur: 0 };
    const periodLabel = haPowerPeriod === "day" ? "Hoy" : haPowerPeriod === "week" ? "Esta semana" : "Este mes";
    parts.push(`
      <div class="bambu-power-box">
        <div class="ha-health-row">
          <span>⚡ <strong>${escapeHtml(p.name || "Enchufe Bambulina")}</strong></span>
          <span class="uptime-pill up">${p.watts} W ahora</span>
        </div>
        <div class="power-tabs">
          <button type="button" class="power-tab ${haPowerPeriod === "day" ? "active" : ""}" data-pwr-p="day">Día</button>
          <button type="button" class="power-tab ${haPowerPeriod === "week" ? "active" : ""}" data-pwr-p="week">Semana</button>
          <button type="button" class="power-tab ${haPowerPeriod === "month" ? "active" : ""}" data-pwr-p="month">Mes</button>
        </div>
        <div class="power-summary">
          <div>
            <span class="muted small">${periodLabel}</span>
            <strong>${Number(cur.kwh || 0).toFixed(3).replace(".", ",")} kWh</strong>
          </div>
          <div style="text-align:right;">
            <span class="muted small">Coste (${String(p.kwh_price || 0.12).replace(".", ",")} €/kWh)</span>
            <strong class="accent-txt">${fmtEur(cur.eur || 0)}</strong>
          </div>
        </div>
      </div>`);
  }
  if (data.backup) {
    const b = data.backup;
    const ok = !b.stale && b.state === "backed_up";
    const lastStr = b.last_backup
      ? new Date(b.last_backup).toLocaleString("es-ES", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" })
      : "";
    parts.push(`
      <div class="ha-health-row" style="${data.bambu_power ? "padding-top:6px;border-top:1px solid var(--border);" : ""}">
        <span>☁️ Google Drive Backup</span>
        <span class="${ok ? "ha-health-ok" : "ha-health-warn"}">${ok ? "OK" : "⚠️ Revisar"}${b.backups_drive ? ` · ${b.backups_drive} copias` : ""}${lastStr ? ` (${escapeHtml(lastStr)})` : ""}</span>
      </div>`);
  }
  if (!parts.length) {
    card.classList.add("hidden");
    return;
  }
  card.innerHTML = parts.join("");
  card.classList.remove("hidden");
  card.querySelectorAll("[data-pwr-p]").forEach((btn) => {
    btn.addEventListener("click", () => {
      haPowerPeriod = btn.dataset.pwrP;
      renderHaHealth();
    });
  });
}

function renderPrintQueue() {
  const card = $("#dash-print-queue-card");
  if (!card) return;
  const pending = (state.orders3d || []).filter(
    (o) =>
      (o.category || "3d") === "3d" &&
      (o.status === "queued" || o.status === "in_progress") &&
      !(o.linked_prints && o.linked_prints.length) &&
      Number(o.grams || 0) <= 0
  );
  if (!pending.length) {
    card.classList.add("hidden");
    return;
  }
  card.classList.remove("hidden");
  card.innerHTML =
    `<div class="ha-health-row"><strong>🖨️ Pendientes de imprimir (${pending.length})</strong><span class="muted small">Sin impresión ligada</span></div>` +
    pending
      .map(
        (o) => `
        <div class="ha-health-row" style="padding-top:6px;border-top:1px solid var(--border);">
          <div style="min-width:0;">
            <div style="font-weight:700;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${escapeHtml(o.title)}</div>
            <div class="muted small">${o.client ? `👤 ${escapeHtml(o.client)} · ` : ""}${fmtEur(o.price)}</div>
          </div>
          ${state.bambuData?.task_name ? `<button type="button" class="btn btn-secondary btn-compact" data-pq-link="${escapeHtml(o.id)}">🖨️ Ligar</button>` : `<button type="button" class="btn btn-secondary btn-compact" data-pq-edit="${escapeHtml(o.id)}">Editar</button>`}
        </div>`
      )
      .join("");
  card.querySelectorAll("[data-pq-link]").forEach((btn) =>
    btn.addEventListener("click", () => {
      if (!state.bambuData) return;
      openBambuLinkModal(state.bambuData);
      const sel = $("#blink-existing-order");
      if (sel) {
        sel.value = btn.dataset.pqLink;
        $("#blink-new-fields")?.classList.add("hidden");
        updateBambuLinkCalc();
      }
    })
  );
  card.querySelectorAll("[data-pq-edit]").forEach((btn) =>
    btn.addEventListener("click", () => openOrderModal(btn.dataset.pqEdit))
  );
}

async function notifyBuyerFromOrder(order) {
  if (!order) return;
  const cName = String(order.client || "").toLowerCase().trim();
  const oTitle = String(order.title || "").toLowerCase().trim();
  const conv =
    (state.conversations || []).find((c) => {
      const wn = String(c.with_user?.name || "").toLowerCase();
      const it = String(c.item?.title || "").toLowerCase();
      return (cName && wn.includes(cName.split(" ")[0])) || (oTitle && (it.includes(oTitle) || oTitle.includes(it)));
    }) || null;
  if (!conv) {
    return showToast("No se encontró el chat del comprador en la bandeja", 3500);
  }
  const msg = `¡Hola${order.client ? ` ${order.client.split(" ")[0]}` : ""}! Ya tengo tu pieza recién impresa, la preparo y te la envío enseguida 📦😊`;
  if (!confirm(`¿Enviar este aviso al chat de ${conv.with_user?.name}?\n\n"${msg}"`)) return;
  const res = await api(`conversations/${encodeURIComponent(conv.id)}/reply`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ message: msg, profile_id: conv.profile_id || "primary" }),
  });
  showToast(res.ok ? `📲 Aviso enviado a ${conv.with_user?.name} ✓` : (res.error || "Error enviando mensaje"), 4000);
}

async function loadHaHealth() {
  try {
    haHealthCache = await api("ha/system-health");
    renderHaHealth();
  } catch (_) {}
}

function openCalendarModal({ summary = "", desc = "", location = "Santa Perpètua de Mogoda" } = {}) {
  $("#cal-summary").value = summary;
  $("#cal-desc").value = desc;
  $("#cal-location").value = location;
  const d = new Date();
  d.setDate(d.getDate() + 1);
  d.setHours(18, 0, 0, 0);
  const pad = (n) => String(n).padStart(2, "0");
  $("#cal-start").value = `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:00`;
  openModal("calendar-modal");
}

$("#calendar-back")?.addEventListener("click", () => closeModal("calendar-modal"));

$("#btn-chat-calendar")?.addEventListener("click", () => {
  const conv = state.activeConv;
  if (!conv) return;
  const item = conv.item?.title || "Artículo Wallapop";
  const buyer = conv.with_user?.name || "Comprador";
  const price = conv.item?.price != null ? `${conv.item.price} €` : "";
  openCalendarModal({
    summary: `Entrega Wallapop: ${item} (${buyer})`,
    desc: `Cliente: ${buyer}\nArtículo: ${item}${price ? `\nPrecio: ${price}` : ""}`,
  });
});

$("#btn-ord-calendar")?.addEventListener("click", () => {
  const title = $("#ord-title").value.trim() || "Pedido 3D";
  const client = $("#ord-client").value.trim();
  const price = $("#ord-price").value.trim();
  const notes = $("#ord-notes").value.trim();
  openCalendarModal({
    summary: `Entrega 3D: ${title}${client ? ` (${client})` : ""}`,
    desc: [client ? `Cliente: ${client}` : "", price ? `Precio: ${price} €` : "", notes].filter(Boolean).join("\n"),
  });
});

$("#cal-form")?.addEventListener("submit", async (e) => {
  e.preventDefault();
  const btn = $("#btn-cal-save");
  btn.disabled = true;
  btn.textContent = "Guardando...";
  try {
    const res = await api("ha/calendar/event", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        summary: $("#cal-summary").value.trim(),
        start_at: $("#cal-start").value,
        duration_min: Number($("#cal-duration").value || 30),
        location: $("#cal-location").value.trim(),
        description: $("#cal-desc").value.trim(),
      }),
    });
    if (res.ok) {
      closeModal("calendar-modal");
      showToast("📅 Entrega guardada en tu Google Calendar ✓", 3500);
    } else {
      showToast(res.error || res.message || "Error creando evento", 4000);
    }
  } finally {
    btn.disabled = false;
    btn.textContent = "📅 Guardar en Google Calendar";
  }
});

$("#btn-test-ha-notify")?.addEventListener("click", async () => {
  const res = await api("notify/test", { method: "POST" });
  showToast(res.ok ? "📲 Aviso enviado a tu App de Home Assistant ✓" : (res.message || "Error enviando aviso HA"), 3500);
});

// --- MakerWorld / .3mf / Captura Handy / Catálogo Bambulina ---
let mwSelected = null;

function switchMwTab(tab) {
  $$("#mw-tabs .pill").forEach((p) => p.classList.toggle("active", p.dataset.mwTab === tab));
  ["3mf", "shot", "catalog"].forEach((t) => {
    const el = $(`#mw-pane-${t}`);
    if (el) el.classList.toggle("hidden", t !== tab);
  });
  if (tab === "catalog") loadBambuCatalog();
}

function updateMwSelectedCalc() {
  const box = $("#mw-selected-box");
  if (!mwSelected || !box) return;
  box.classList.remove("hidden");
  const r = state.rates3d || {};
  const matSel = $("#mw-material");
  const filRate = Number(matSel.value || r.filament_eur_kg || 12);
  const matName = matSel.options[matSel.selectedIndex]?.dataset?.name || "PLA";
  const grams = Number(mwSelected.grams || 0);
  const hours = Number(mwSelected.hours || 0) || (grams > 0 ? Math.max(0.3, Math.round((grams / 30) * 10) / 10) : 0);
  const margin = Number($("#mw-margin").value || 10);
  const labor = 15;
  const pack = Number(r.packaging_eur ?? 0.5);
  const cost =
    (grams / 1000) * filRate +
    hours * Number(r.electricity_eur_h ?? 0.06) +
    hours * Number(r.wear_eur_h ?? 0.15) +
    (labor / 60) * Number(r.labor_eur_h ?? 10) +
    pack;
  const suggested = Math.max(3, Math.ceil(cost + margin));
  mwSelected._calc = { cost, suggested, hours, matName, filRate };
  $("#mw-sel-title").textContent = mwSelected.title || "Modelo 3D";
  $("#mw-sel-meta").textContent = `${grams} g · ${hours} h · ${matName}`;
  $("#mw-cost").textContent = fmtEur(cost);
  $("#mw-price").textContent = `${suggested} €`;
}

function selectMwItem(item, cardEl) {
  mwSelected = item;
  $$(".mw-item-card").forEach((c) => c.classList.remove("selected"));
  if (cardEl) cardEl.classList.add("selected");
  updateMwSelectedCalc();
}

function openMakerWorldModal(defaultTab = "3mf") {
  switchMwTab(defaultTab);
  openModal("bambu-studio-modal");
}

$("#btn-open-makerworld")?.addEventListener("click", () => openMakerWorldModal("3mf"));
$("#btn-pub-open-mw")?.addEventListener("click", () => openMakerWorldModal("3mf"));
$("#bambu-studio-back")?.addEventListener("click", () => closeModal("bambu-studio-modal"));
$$("#mw-tabs .pill").forEach((p) => p.addEventListener("click", () => switchMwTab(p.dataset.mwTab)));
$("#mw-material")?.addEventListener("change", updateMwSelectedCalc);
$("#mw-margin")?.addEventListener("input", updateMwSelectedCalc);

// Tab 1: .3mf upload
$("#btn-mw-pick-3mf")?.addEventListener("click", () => $("#mw-3mf-file").click());
$("#mw-3mf-file")?.addEventListener("change", async () => {
  const file = $("#mw-3mf-file").files?.[0];
  if (!file) return;
  const btn = $("#btn-mw-pick-3mf");
  const box = $("#mw-3mf-results");
  btn.disabled = true;
  btn.textContent = "⏳ Leyendo archivo .3mf...";
  try {
    const fd = new FormData();
    fd.append("file", file, file.name);
    const data = await api("bambu/parse-3mf", { method: "POST", body: fd });
    if (!data.ok) {
      showToast(data.error || "No se pudo leer el .3mf", 4500);
      return;
    }
    const plates = data.plates || [];
    const options = [];
    if (plates.length > 1 && data.total_grams > 0) {
      options.push({
        title: `${data.title} (Completo · ${plates.length} platos)`,
        grams: data.total_grams,
        hours: data.total_hours,
        colors: plates.flatMap((p) => p.filaments || []).slice(0, 6),
        image_b64: plates[0]?.image_b64 || "",
      });
    }
    plates.forEach((p) => {
      options.push({
        title: plates.length === 1 ? data.title : `${data.title} · ${p.name}`,
        grams: p.grams || 0,
        hours: p.hours || 0,
        colors: p.filaments || [],
        image_b64: p.image_b64 || "",
      });
    });

    box.innerHTML =
      (!data.sliced
        ? `<div class="log-row"><div class="log-warn">⚠️ Este .3mf no está laminado todavía (no trae gramos/horas). Lamínalo en Bambu Studio o usa una captura de Bambu Handy.</div></div>`
        : "") +
      options
        .map((o, idx) => {
          const thumb = o.image_b64 ? `<img class="mw-item-thumb" src="data:image/jpeg;base64,${o.image_b64}" alt="" />` : "";
          const cols = (o.colors || [])
            .map((f) => `<span class="mw-color-chip"><i style="background:${escapeHtml(f.color || "#13c1ac")}"></i>${escapeHtml(f.type || "PLA")} ${f.grams ? `${f.grams}g` : ""}</span>`)
            .join("");
          return `
            <div class="mw-item-card" data-mw-3mf-idx="${idx}">
              ${thumb}
              <div class="mw-item-body">
                <div class="mw-item-title">${escapeHtml(o.title)}</div>
                <div class="mw-item-sub">🧵 ${o.grams} g · ⏱️ ${o.hours} h</div>
                ${cols ? `<div class="mw-color-row">${cols}</div>` : ""}
              </div>
            </div>`;
        })
        .join("");
    box.classList.remove("hidden");
    $$("[data-mw-3mf-idx]").forEach((el) => {
      el.addEventListener("click", () => selectMwItem(options[Number(el.dataset.mw3mfIdx)], el));
    });
    if (options.length) {
      const firstEl = box.querySelector("[data-mw-3mf-idx='0']");
      selectMwItem(options[0], firstEl);
    }
    showToast(`✅ .3mf leído: ${data.total_grams}g · ${data.total_hours}h`);
  } finally {
    btn.disabled = false;
    btn.textContent = "📂 Subir archivo .3mf (Bambu Studio / MakerWorld)";
    $("#mw-3mf-file").value = "";
  }
});

// Tab 2: Captura Handy / MakerWorld
$("#btn-mw-pick-shot")?.addEventListener("click", () => $("#mw-shot-file").click());
$("#mw-shot-file")?.addEventListener("change", async () => {
  const file = $("#mw-shot-file").files?.[0];
  if (!file) return;
  const btn = $("#btn-mw-pick-shot");
  const box = $("#mw-shot-results");
  btn.disabled = true;
  btn.textContent = "✨ Leyendo captura con IA...";
  try {
    const compressed = await compressImageForAI(file, 1400);
    const fd = new FormData();
    fd.append("photo", compressed, "makerworld.jpg");
    const data = await api("bambu/scan-screenshot", { method: "POST", body: fd });
    const res = data.ok && data.result ? data.result : null;
    const profiles = res && Array.isArray(res.profiles) ? res.profiles : [];
    if (!profiles.length) {
      showToast(data.error || "No se detectaron perfiles con gramos/horas en la captura", 4500);
      return;
    }
    const items = profiles.map((p) => ({
      title: profiles.length === 1 ? (res.title || p.name) : `${res.title || "Modelo 3D"} · ${p.name}`,
      grams: Number(p.grams || 0),
      hours: Number(p.hours || 0),
      notes: [res.notes, p.colors, p.material].filter(Boolean).join(" · "),
      image_file: file,
    }));
    box.innerHTML = items
      .map(
        (it, idx) => `
          <div class="mw-item-card" data-mw-shot-idx="${idx}">
            <div class="mw-item-body">
              <div class="mw-item-title">${escapeHtml(it.title)}</div>
              <div class="mw-item-sub">🧵 ${it.grams} g · ⏱️ ${it.hours} h${it.notes ? ` · ${escapeHtml(it.notes)}` : ""}</div>
            </div>
          </div>`
      )
      .join("");
    box.classList.remove("hidden");
    $$("[data-mw-shot-idx]").forEach((el) => {
      el.addEventListener("click", () => selectMwItem(items[Number(el.dataset.mwShotIdx)], el));
    });
    selectMwItem(items[0], box.querySelector("[data-mw-shot-idx='0']"));
    showToast(`✨ ${items.length} perfil(es) detectado(s)`);
  } finally {
    btn.disabled = false;
    btn.textContent = "📱 Subir captura de MakerWorld / Bambu Handy";
    $("#mw-shot-file").value = "";
  }
});

// Tab 3: Catálogo Bambulina
async function loadBambuCatalog() {
  const list = $("#mw-catalog-list");
  if (!list) return;
  list.innerHTML = `<div class="muted small">Cargando catálogo de Bambulina...</div>`;
  const data = await api("bambu/catalog");
  const items = data.ok ? (data.items || []) : [];
  if (!items.length) {
    list.innerHTML = `<div class="empty-card"><h3>Catálogo vacío todavía</h3><p>Cada pieza que imprimas en tu Bambulina A1 se guardará aquí automáticamente con sus gramos, horas y portada.</p></div>`;
    return;
  }
  list.innerHTML = items
    .map((it, idx) => {
      const thumb = it.has_image ? `<img class="mw-item-thumb" src="./api/bambu/catalog/${encodeURIComponent(it.id)}/image" alt="" />` : "";
      const cols = (it.colors || [])
        .map((c) => `<span class="mw-color-chip"><i style="background:${escapeHtml(c.color || "#13c1ac")}"></i>${escapeHtml(c.name || "PLA")}</span>`)
        .join("");
      return `
        <div class="mw-item-card" data-mw-cat-idx="${idx}">
          ${thumb}
          <div class="mw-item-body">
            <div class="mw-item-title">${escapeHtml(it.title)}</div>
            <div class="mw-item-sub">🧵 ${it.grams} g · ⏱️ ${it.hours} h</div>
            ${cols ? `<div class="mw-color-row">${cols}</div>` : ""}
          </div>
          <button type="button" class="btn-dismiss-cold" data-mw-cat-del="${escapeHtml(it.id)}" title="Quitar">✕</button>
        </div>`;
    })
    .join("");
  $$("[data-mw-cat-idx]").forEach((el) => {
    el.addEventListener("click", () => {
      const raw = items[Number(el.dataset.mwCatIdx)];
      selectMwItem(
        {
          title: raw.title,
          grams: raw.grams,
          hours: raw.hours,
          notes: (raw.colors || []).map((c) => c.name).join(", "),
          catalog_img_url: raw.has_image ? `./api/bambu/catalog/${encodeURIComponent(raw.id)}/image` : "",
        },
        el
      );
    });
  });
  $$("[data-mw-cat-del]").forEach((btn) => {
    btn.addEventListener("click", async (e) => {
      e.stopPropagation();
      await api(`bambu/catalog/${encodeURIComponent(btn.dataset.mwCatDel)}`, { method: "DELETE" });
      loadBambuCatalog();
    });
  });
}

// Actions: -> Presupuestador or -> Publicar anuncio Wallapop
$("#btn-mw-to-quote")?.addEventListener("click", () => {
  if (!mwSelected) return;
  const c = mwSelected._calc || {};
  $("#q-title").value = mwSelected.title || "";
  $("#q-grams").value = Math.round(mwSelected.grams || 0);
  $("#q-hours").value = Number((c.hours || mwSelected.hours || 0).toFixed(1));
  $("#q-margin").value = Number($("#mw-margin").value || 10);
  closeModal("bambu-studio-modal");
  updateQuoteCalc();
  openModal("quote-modal");
});

$("#btn-mw-to-publish")?.addEventListener("click", async () => {
  if (!mwSelected) return;
  const c = mwSelected._calc || {};
  $("#pub-title").value = (mwSelected.title || "").slice(0, 50);
  $("#pub-price").value = c.suggested || "";
  $("#pub-ai-grams").value = mwSelected.grams ? Math.round(mwSelected.grams) : "";
  $("#pub-condition").value = "new";
  const hintParts = [c.matName ? `Impreso en 3D en ${c.matName}` : "Impreso en 3D", mwSelected.notes || ""].filter(Boolean);
  $("#pub-ai-hint").value = hintParts.join(" · ");

  // Attach image if extracted from .3mf or Bambulina catalog
  try {
    if (mwSelected.image_b64) {
      const bin = atob(mwSelected.image_b64);
      const bytes = new Uint8Array(bin.length);
      for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
      const f = new File([bytes], `makerworld_${Date.now()}.jpg`, { type: "image/jpeg" });
      state.publishPhotos.unshift({ file: f, url: URL.createObjectURL(f), source: "ai" });
      renderPublishPhotos();
    } else if (mwSelected.catalog_img_url) {
      const blob = await fetch(mwSelected.catalog_img_url, { credentials: "same-origin" }).then((r) => r.blob());
      if (blob && blob.size > 500) {
        const f = new File([blob], `bambulina_${Date.now()}.jpg`, { type: "image/jpeg" });
        state.publishPhotos.unshift({ file: f, url: URL.createObjectURL(f), source: "ai" });
        renderPublishPhotos();
      }
    }
  } catch (_) {}

  updatePublishGramsPreview();
  closeModal("bambu-studio-modal");
  switchTab("publish");
  showToast("Datos cargados en Publicar · pulsa ✨ IA o publica directo 🚀", 4000);
});

// --- Multi-Profile Wallapop & Hourly Cloner ---
function getSelectedPublishProfiles() {
  const chks = $$(".pub-prof-chk");
  if (!chks.length) return "all";
  const picked = chks.filter((c) => c.checked).map((c) => c.value);
  return picked.length ? picked.join(",") : "all";
}

function renderProfilesUI() {
  const profs = state.profiles || [];
  const list = $("#profiles-list");
  if (list) {
    list.innerHTML = profs
      .map(
        (p) => `
        <div class="prof-row">
          <div style="display:flex;align-items:center;gap:8px;min-width:0;">
            <span class="ams-dot" style="background:${escapeHtml(p.color || "#13c1ac")}"></span>
            <div>
              <strong>${escapeHtml(p.name)}</strong>${p.is_primary ? ` <span class="muted small">(Principal)</span>` : ""}
              <div class="muted small">${p.logged_in ? "✅ Conectado" : "⚠️ Sin sesión"}</div>
            </div>
          </div>
          <div style="display:flex;align-items:center;gap:8px;">
            <label class="field checkbox-field inline-check" style="font-size:12px;">
              <input type="checkbox" class="prof-en-chk" data-pid="${escapeHtml(p.id)}" ${p.enabled ? "checked" : ""} />
              <span>Activo</span>
            </label>
            ${!p.is_primary ? `<button type="button" class="btn-dismiss-cold" data-prof-del="${escapeHtml(p.id)}" title="Eliminar">✕</button>` : ""}
          </div>
        </div>`
      )
      .join("");
    $$(".prof-en-chk").forEach((c) =>
      c.addEventListener("change", async () => {
        await api(`profiles/${encodeURIComponent(c.dataset.pid)}`, {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ enabled: c.checked }),
        });
        await loadProfiles();
        showToast("Perfil actualizado ✓");
      })
    );
    $$("[data-prof-del]").forEach((b) =>
      b.addEventListener("click", async () => {
        if (!confirm("¿Eliminar este perfil secundario de Wallapop?")) return;
        await api(`profiles/${encodeURIComponent(b.dataset.profDel)}`, { method: "DELETE" });
        await loadProfiles();
        showToast("Perfil eliminado");
      })
    );
  }

  // Publish target checkboxes (shown when >1 profile)
  const pubBox = $("#pub-profiles-box");
  const pubChecks = $("#pub-profiles-checks");
  if (pubBox && pubChecks) {
    if (profs.length > 1) {
      pubBox.classList.remove("hidden");
      pubChecks.innerHTML = profs
        .map(
          (p) => `
          <label class="field checkbox-field inline-check" style="font-size:13px;">
            <input type="checkbox" class="pub-prof-chk" value="${escapeHtml(p.id)}" ${p.enabled ? "checked" : ""} />
            <span><i class="ams-dot" style="display:inline-block;vertical-align:middle;margin-right:5px;background:${escapeHtml(p.color || "#13c1ac")}"></i>${escapeHtml(p.name)}</span>
          </label>`
        )
        .join("");
    } else {
      pubBox.classList.add("hidden");
    }
  }

  // Hourly profile cloner (shown when >=2 profiles)
  const cloneBox = $("#clone-box");
  if (cloneBox) {
    if (profs.length >= 2) {
      cloneBox.classList.remove("hidden");
      const opts = profs.map((p) => `<option value="${escapeHtml(p.id)}">${escapeHtml(p.name)}</option>`).join("");
      $("#clone-src").innerHTML = opts;
      $("#clone-dst").innerHTML = opts;
      $("#clone-src").value = profs[0].id;
      $("#clone-dst").value = profs[1].id;
    } else {
      cloneBox.classList.add("hidden");
    }
  }
}

async function loadProfiles() {
  try {
    const data = await api("profiles");
    if (data.ok) {
      state.profiles = data.profiles || [];
      renderProfilesUI();
    }
  } catch (_) {}
}

$("#btn-add-profile")?.addEventListener("click", async () => {
  const name = $("#prof-new-name").value.trim();
  const cookies = $("#prof-new-cookies").value.trim();
  const email = $("#prof-new-email").value.trim();
  const password = $("#prof-new-pass").value;
  if (!name) return showToast("Pon un nombre al perfil (ej. Perfil 2)");
  if (!cookies && (!email || !password)) return showToast("Pega cookies o introduce email y contraseña");
  const btn = $("#btn-add-profile");
  btn.disabled = true;
  btn.textContent = "Verificando perfil...";
  try {
    const res = await api("profiles", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name, cookies, email, password }),
    });
    if (res.ok) {
      $("#prof-new-name").value = "";
      $("#prof-new-cookies").value = "";
      $("#prof-new-email").value = "";
      $("#prof-new-pass").value = "";
      showToast(`✅ Perfil "${name}" conectado`, 3500);
      await loadProfiles();
      loadInbox();
    } else {
      showToast(res.error || "No se pudo conectar el perfil", 4500);
    }
  } finally {
    btn.disabled = false;
    btn.textContent = "+ Conectar nuevo perfil";
  }
});

$("#btn-run-clone")?.addEventListener("click", async () => {
  const src = $("#clone-src").value;
  const dst = $("#clone-dst").value;
  const hours = Number($("#clone-hours").value || 2);
  const skip = $("#clone-skip-existing").checked;
  if (!src || !dst || src === dst) return showToast("Elige origen y destino distintos");
  if (!confirm(`¿Duplicar todos los anuncios activos del perfil origen al destino subiendo 1 cada ${hours}h?`)) return;
  const btn = $("#btn-run-clone");
  btn.disabled = true;
  btn.textContent = "Programando cola...";
  try {
    const res = await api("profiles/clone-schedule", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        source_profile_id: src,
        target_profile_id: dst,
        interval_hours: hours,
        skip_existing: skip,
      }),
    });
    if (res.ok) {
      showToast(res.message || "Duplicación programada 🚀", 5000);
      loadScheduled();
    } else {
      showToast(res.error || "Error programando duplicación", 4500);
    }
  } finally {
    btn.disabled = false;
    btn.textContent = "🚀 Programar duplicación entre perfiles";
  }
});

// --- Bambulina Link Print to Client / Order ---
function updateBambuLinkCalc() {
  const r = state.rates3d || {};
  const grams = Number($("#blink-grams").value || 0);
  const hours = Number($("#blink-hours").value || 0);
  const existingId = $("#blink-existing-order").value;
  const existingOrd = existingId ? state.orders3d.find((o) => o.id === existingId) : null;
  const price = existingOrd ? Number(existingOrd.price || 0) : Number($("#blink-price").value || 0);
  const cost =
    (grams / 1000) * Number(r.filament_eur_kg || 11) +
    hours * Number(r.electricity_eur_h || 0.06) +
    hours * Number(r.wear_eur_h || 0.15) +
    (10 / 60) * Number(r.labor_eur_h || 10) +
    Number(r.packaging_eur ?? 0.5);
  const profit = price - cost;
  $("#blink-cost").textContent = fmtEur(cost);
  $("#blink-profit").textContent = `${profit >= 0 ? "+" : ""}${fmtEur(profit)}`;
}

function openBambuLinkModal(data) {
  const task = data.task_name || "";
  const grams = Math.round(data.weight_g || 0);
  const hours = Number((data.total_hours || data.elapsed_h || 0).toFixed(1));
  $("#blink-task").value = task;
  $("#blink-grams").value = grams;
  $("#blink-hours").value = hours;
  $("#blink-subtitle").textContent = task;
  $("#blink-tech-info").innerHTML = `<strong>📦 ${escapeHtml(task)}</strong><div class="muted small">🧵 ${grams} g · ⏱️ ${hours} h estimadas en Bambulina A1</div>`;

  // Populate existing in-progress orders
  const sel = $("#blink-existing-order");
  const activeOrders = (state.orders3d || []).filter((o) => (o.category || "3d") === "3d" && o.status !== "cancelled");
  const salesList = state.salesOngoing || [];
  const salesOpts = salesList
    .map((s, idx) => {
      const buyer = s.buyer || "Comprador Wallapop";
      const priceTxt = s.price ? ` (${s.price})` : "";
      return `<option value="sale:${idx}">🛒 ${escapeHtml(buyer)} · ${escapeHtml(s.title || "Venta")}${escapeHtml(priceTxt)}</option>`;
    })
    .join("");

  sel.innerHTML =
    `<option value="">+ Crear pedido nuevo para esta impresión</option>` +
    (activeOrders.length
      ? `<optgroup label="📦 Pedidos 3D en curso">` +
        activeOrders.map((o) => `<option value="${escapeHtml(o.id)}">${escapeHtml(o.client || "Sin cliente")} · ${escapeHtml(o.title)} (${fmtEur(o.price)})</option>`).join("") +
        `</optgroup>`
      : "") +
    (salesOpts ? `<optgroup label="🛒 Ventas en curso de Wallapop">${salesOpts}</optgroup>` : "");

  // Autocomplete client names from Wallapop chats + sales + previous orders
  const names = new Set();
  (state.conversations || []).forEach((c) => { if (c.with_user?.name) names.add(c.with_user.name); });
  salesList.forEach((s) => { if (s.buyer) names.add(s.buyer); });
  (state.orders3d || []).forEach((o) => { if (o.client) names.add(o.client); });
  $("#blink-clients-datalist").innerHTML = Array.from(names).map((n) => `<option value="${escapeHtml(n)}"></option>`).join("");

  const linked = data.linked_order || null;
  if (linked) {
    sel.value = linked.id;
    $("#blink-client").value = linked.client || "";
    $("#blink-title").value = linked.title || task;
    $("#blink-price").value = linked.price ?? "";
    $("#btn-blink-unlink").classList.remove("hidden");
  } else {
    sel.value = "";
    $("#blink-client").value = "";
    $("#blink-title").value = task.replace(/_/g, " ");
    $("#blink-price").value = "";
    $("#btn-blink-unlink").classList.add("hidden");
  }
  $("#blink-new-fields").classList.toggle("hidden", Boolean(sel.value));
  updateBambuLinkCalc();
  openModal("bambu-link-modal");
}

$("#bambu-link-back")?.addEventListener("click", () => closeModal("bambu-link-modal"));
$("#blink-existing-order")?.addEventListener("change", () => {
  const val = $("#blink-existing-order").value || "";
  if (val.startsWith("sale:")) {
    const idx = Number(val.slice(5));
    const s = (state.salesOngoing || [])[idx];
    if (s) {
      $("#blink-client").value = s.buyer || "";
      $("#blink-title").value = s.title || "";
      const pNum = parseFloat(String(s.price || "0").replace(",", ".").replace(/[^0-9.]/g, "")) || 0;
      $("#blink-price").value = pNum ? String(pNum) : "";
    }
    $("#blink-new-fields").classList.remove("hidden");
  } else {
    $("#blink-new-fields").classList.toggle("hidden", Boolean(val));
  }
  updateBambuLinkCalc();
});
$("#blink-price")?.addEventListener("input", updateBambuLinkCalc);

$("#bambu-link-form")?.addEventListener("submit", async (e) => {
  e.preventDefault();
  const rawOrderVal = $("#blink-existing-order").value || "";
  const payload = {
    task_name: $("#blink-task").value,
    grams: Number($("#blink-grams").value || 0),
    print_hours: Number($("#blink-hours").value || 0),
    order_id: rawOrderVal.startsWith("sale:") ? "" : rawOrderVal,
    client: $("#blink-client").value.trim(),
    title: $("#blink-title").value.trim(),
    price: Number($("#blink-price").value || 0),
  };
  const res = await api("bambu/link-order", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (res.ok) {
    closeModal("bambu-link-modal");
    showToast(`✅ Impresión ligada a ${res.order?.client || "pedido"} · Coste ${fmtEur(res.order?.total_cost)}`, 4000);
    loadBambu();
    loadOrders3D();
  } else {
    showToast(res.error || "Error ligando impresión", 4000);
  }
});

$("#btn-blink-unlink")?.addEventListener("click", async () => {
  const task = $("#blink-task").value;
  await api(`bambu/link-order?task_name=${encodeURIComponent(task)}`, { method: "DELETE" });
  closeModal("bambu-link-modal");
  showToast("Enlace quitado");
  loadBambu();
});

let activeSaleTx = null;

function inpostUrlForSale(tx) {
  const rid = tx?.request_id || tx?.id || "";
  return rid
    ? `https://es.wallapop.com/app/chat/map/delivery?method=dropoff&mode=info&requestId=${encodeURIComponent(rid)}`
    : "https://www.inpost.es/";
}

async function openSaleLabelModal(tx) {
  activeSaleTx = tx;
  const rid = tx.request_id || tx.id || "";
  $("#slabel-title").textContent = `🏷️ ${tx.title || "Envío Wallapop"}`;
  $("#slabel-subtitle").textContent = `${tx.price || ""}${tx.buyer ? ` · Comprador: ${tx.buyer}` : ""}`;
  $("#slabel-info").innerHTML = `
    <div><strong>Estado:</strong> ${escapeHtml(tx.detail || "En curso")} ${tx.counter ? `<span style="color:#ffad5c;font-weight:700;">(${escapeHtml(tx.counter)})</span>` : ""}</div>
    ${tx.shipping_code ? `<div><strong>Código de envío:</strong> <code>${escapeHtml(tx.shipping_code)}</code></div>` : ""}
  `;
  const wpLink = $("#slabel-wp-link");
  const isAccept = (tx.tracking_url || "").includes("/selling/accept") || /selecciona un m[eé]todo/i.test(tx.detail || "");
  wpLink.href = isAccept
    ? (tx.tracking_url || "https://es.wallapop.com/app/sales")
    : (rid ? `https://es.wallapop.com/app/delivery/tracking/${encodeURIComponent(rid)}/shipping-label` : (tx.tracking_url || "https://es.wallapop.com/app/sales"));
  wpLink.textContent = isAccept ? "✅ Aceptar venta y elegir envío ↗" : "🏷️ Abrir etiqueta envío ↗";
  $("#slabel-inpost-link").href = inpostUrlForSale(tx);

  const showQr = (url) => {
    const wrap = $("#slabel-qr-wrap");
    const img = $("#slabel-qr-img");
    if (url) {
      img.onerror = () => {
        wrap.classList.add("hidden");
      };
      img.src = url;
      $("#slabel-url-input").value = url;
      wrap.classList.remove("hidden");
    } else {
      $("#slabel-url-input").value = "";
      wrap.classList.add("hidden");
    }
  };
  showQr(tx.label_url || "");
  openModal("sale-label-modal");

  if (!tx.label_url && rid) {
    try {
      const res = await api(`sales/${encodeURIComponent(rid)}/label?profile_id=${encodeURIComponent(tx.profile_id || "primary")}`);
      if (res.ok && res.label_url) {
        tx.label_url = res.label_url;
        showQr(res.label_url);
      }
    } catch (_) {}
  }
}

$("#sale-label-back")?.addEventListener("click", () => closeModal("sale-label-modal"));
$("#btn-slabel-paste")?.addEventListener("click", async () => {
  try {
    const txt = await navigator.clipboard.readText();
    if (txt) {
      $("#slabel-url-input").value = txt.trim();
      $("#btn-slabel-save").click();
    }
  } catch {
    showToast("Pega el enlace manualmente en la caja");
  }
});
$("#btn-slabel-upload")?.addEventListener("click", () => $("#slabel-file")?.click());
$("#slabel-file")?.addEventListener("change", async () => {
  const file = $("#slabel-file").files?.[0];
  if (!file || !activeSaleTx) return;
  const rid = activeSaleTx.request_id || activeSaleTx.id || "";
  const fd = new FormData();
  fd.append("photo", file, "label.jpg");
  const res = await api(`sales/${encodeURIComponent(rid)}/label-upload`, { method: "POST", body: fd });
  $("#slabel-file").value = "";
  if (res.ok && res.label_url) {
    activeSaleTx.label_url = res.label_url;
    $("#slabel-qr-img").onerror = null;
    $("#slabel-qr-img").src = res.label_url;
    $("#slabel-url-input").value = res.label_url;
    $("#slabel-qr-wrap").classList.remove("hidden");
    showToast("📸 QR de etiqueta guardado en la app ✓");
  } else {
    showToast(res.error || "No se pudo subir la imagen", 3500);
  }
});

$("#btn-slabel-save")?.addEventListener("click", async () => {
  if (!activeSaleTx) return;
  const rid = activeSaleTx.request_id || activeSaleTx.id || "";
  const url = $("#slabel-url-input").value.trim();
  const res = await api(`sales/${encodeURIComponent(rid)}/label`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ label_url: url }),
  });
  if (!res.ok) {
    return showToast(res.error || "Enlace inválido", 4500);
  }
  activeSaleTx.label_url = url;
  if (url) {
    $("#slabel-qr-img").onerror = () => $("#slabel-qr-wrap").classList.add("hidden");
    $("#slabel-qr-img").src = url;
    $("#slabel-qr-wrap").classList.remove("hidden");
    showToast("QR de etiqueta guardado en la app ✓");
  } else {
    $("#slabel-qr-wrap").classList.add("hidden");
    showToast("Etiqueta quitada");
  }
});

async function loadDashSales() {
  const card = $("#dash-sales-card");
  if (!card) return;
  try {
    const data = await api("sales");
    const ongoing = (data.ok && data.ongoing) || [];
    state.salesOngoing = ongoing;
    if (!ongoing.length) {
      card.classList.add("hidden");
      return;
    }
    card.classList.remove("hidden");
    const rows = ongoing.map((tx, idx) => {
      const inpostUrl = inpostUrlForSale(tx);
      const numMatch = String(tx.price || "").replace(",", ".").match(/[\d.]+/);
      const numPrice = numMatch ? Number(numMatch[0]) : 0;
      return `
        <div class="sale-dash-row">
          <div class="sale-dash-top">
            ${tx.image_url ? `<img class="sale-dash-thumb" src="${escapeHtml(tx.image_url)}" alt="" />` : ""}
            <div style="flex:1;min-width:0;">
              <div class="biz-card-top">
                <span class="biz-card-title" style="white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${escapeHtml(tx.title || "Venta")}</span>
                <strong class="accent-txt">${escapeHtml(tx.price || "")}</strong>
              </div>
              <div class="muted small">
                ${tx.buyer ? `👤 ${escapeHtml(tx.buyer)} · ` : ""}${escapeHtml(tx.detail || "En curso")}${tx.counter ? ` · <span style="color:#ffad5c;font-weight:700;">${escapeHtml(tx.counter)}</span>` : ""}
              </div>
              ${tx.shipping_code ? `<div class="muted small">📦 Código: <strong>${escapeHtml(tx.shipping_code)}</strong></div>` : ""}
            </div>
          </div>
          <div class="sched-actions" style="flex-wrap:wrap;margin-top:2px;">
            <button type="button" class="btn btn-primary" data-dsale-label="${idx}">🏷️ Etiqueta</button>
            <a class="btn btn-secondary" style="text-decoration:none;" href="${escapeHtml(inpostUrl)}" target="_blank" rel="noopener">📍 Punto entrega ↗</a>
            <button type="button" class="btn btn-secondary" data-dsale-ord="${idx}" data-dsale-price="${numPrice}">+ Pedido 3D</button>
          </div>
        </div>`;
    }).join("");
    card.innerHTML = `
      <div class="bambu-head" style="margin-bottom:8px;">
        <div class="bambu-title">📦 Ventas pendientes de entrega (${ongoing.length})</div>
      </div>
      <div class="form-stack" style="gap:8px;">${rows}</div>
    `;
    card.querySelectorAll("[data-dsale-label]").forEach((btn) =>
      btn.addEventListener("click", () => openSaleLabelModal(ongoing[Number(btn.dataset.dsaleLabel)]))
    );
    card.querySelectorAll("[data-dsale-ord]").forEach((btn) =>
      btn.addEventListener("click", () => {
        const tx = ongoing[Number(btn.dataset.dsaleOrd)];
        openOrderModal(null);
        $("#ord-title").value = tx.title || "Venta Wallapop";
        $("#ord-client").value = tx.buyer || "";
        $("#ord-price").value = Number(btn.dataset.dsalePrice || 0);
        $("#ord-status").value = "queued";
        $("#ord-paid").checked = false;
        updateOrderLiveCalc();
      })
    );
  } catch (_) {}
}

// --- Boot ---
async function bootApp() {
  try { history.replaceState({ base: true }, ""); } catch (_) {}
  const auth = await api("auth/status");
  if (auth.password_required && !auth.authenticated) {
    showLock();
    return;
  }
  showApp();
  $("#chat-search").value = "";
  $("#item-search").value = "";
  loadProfiles();
  loadOrders3D();
  loadBambu();
  loadDashSales();
  loadUptime();
  loadHaHealth();
  const ok = await loadStatus();
  if (ok) {
    await loadInbox();
    if (state.pendingConvId) {
      const targetId = state.pendingConvId;
      state.pendingConvId = "";
      try { history.replaceState({ base: true }, "", window.location.pathname); } catch (_) {}
      switchTab("chats");
      openChat(targetId);
    }
  }
}

function appendPackDiscountText(el) {
  if (!el) return;
  const p2 = Number($("#set-pack-2-pct")?.value ?? 10);
  const p3 = Number($("#set-pack-3-pct")?.value ?? 15);
  const snippet = `📦 Descuento por cantidad: 2 uds (-${p2}%) · 3 o más uds (-${p3}%). ¡Escríbeme y te preparo el pack!`;
  const cur = (el.value || "").trim();
  if (cur.includes("Descuento por cantidad")) {
    showToast("Ya incluye el texto de descuento por pack");
    return;
  }
  const next = cur ? `${cur}\n\n${snippet}` : snippet;
  el.value = next.slice(0, 640);
  showToast("Texto de descuento añadido ✓");
}

$("#btn-pub-pack-text")?.addEventListener("click", () => appendPackDiscountText($("#pub-description")));
$("#btn-edit-pack-text")?.addEventListener("click", () => appendPackDiscountText($("#edit-description")));
$("#btn-apply-pack-all")?.addEventListener("click", async () => {
  const p2 = Number($("#set-pack-2-pct")?.value ?? 10);
  const p3 = Number($("#set-pack-3-pct")?.value ?? 15);
  if (!confirm(`¿Añadir el texto de descuento por cantidad (2 uds -${p2}% / 3+ uds -${p3}%) a TODOS tus anuncios activos que aún no lo tengan?`)) return;
  const btn = $("#btn-apply-pack-all");
  btn.disabled = true;
  btn.textContent = "Aplicando a todos los anuncios...";
  try {
    const data = await api("items/apply-pack-discount", { method: "POST" });
    showToast(data.message || data.error || "Completado", 5000);
    if (data.ok) loadItems();
  } finally {
    btn.disabled = false;
    btn.textContent = "📦 Poner este descuento en TODOS mis anuncios";
  }
});

bootApp();
