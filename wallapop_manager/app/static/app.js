const state = {
  conversations: [],
  items: [],
  activeConv: null,
  activeMessages: [],
  activeItem: null,
  aiEnabled: false,
  loggedIn: false,
};

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

function showToast(msg, ms = 2800) {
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

// --- Tabs ---
function switchTab(name) {
  $$(".tab-btn").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
  $$(".tab-panel").forEach((p) => p.classList.toggle("active", p.id === `tab-${name}`));
  if (name === "chats" && state.loggedIn && !state.conversations.length) loadInbox();
  if (name === "items" && state.loggedIn && !state.items.length) loadItems();
}

$$(".tab-btn").forEach((btn) => btn.addEventListener("click", () => switchTab(btn.dataset.tab)));

// --- Status ---
async function loadStatus() {
  const pill = $("#status-pill");
  const details = $("#session-details");
  const data = await api("status");
  state.loggedIn = Boolean(data.logged_in && data.verified);
  state.aiEnabled = Boolean(data.ai_enabled);
  $("#btn-ai-suggest").classList.toggle("hidden", !state.aiEnabled);
  $("#btn-logout-wp").classList.toggle("hidden", !data.logged_in);

  if (data.logged_in && data.verified) {
    pill.textContent = `Conectado · ${data.unread_count ?? 0} sin leer`;
    pill.className = "status-pill ok";
    details.innerHTML = `✅ Sesión activa (${escapeHtml(data.source || "browser")})<br/>Caducidad token actual: ${escapeHtml(data.expiry || "auto-renovable")}`;
    updateBadge(data.unread_count || 0);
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

function updateBadge(n) {
  const b = $("#unread-badge");
  if (n > 0) {
    b.textContent = n;
    b.classList.remove("hidden");
  } else {
    b.classList.add("hidden");
  }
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

function renderInbox() {
  const q = ($("#chat-search").value || "").toLowerCase().trim();
  const list = $("#chats-list");
  const filtered = state.conversations.filter(
    (c) =>
      !q ||
      (c.item.title || "").toLowerCase().includes(q) ||
      (c.with_user.name || "").toLowerCase().includes(q)
  );
  if (!filtered.length) {
    list.innerHTML = `<div class="empty">No hay conversaciones</div>`;
    return;
  }
  list.innerHTML = filtered
    .map(
      (c) => `
      <div class="chat-row" data-id="${escapeHtml(c.id)}">
        <img class="chat-thumb" src="${escapeHtml(c.item.image_url || "./static/icon.svg")}" alt="" />
        <div class="chat-meta">
          <div class="chat-top">
            <span class="chat-user">${escapeHtml(c.with_user.name)}</span>
            <span class="chat-time">${formatTime(c.last_message.timestamp)}</span>
          </div>
          <div class="chat-item-title">${escapeHtml(c.item.title)} · ${c.item.price ?? ""}€</div>
          <div class="chat-last">${c.last_message.from_self ? "Tú: " : ""}${escapeHtml(c.last_message.text)}</div>
        </div>
        ${c.unread > 0 ? `<span class="unread-dot">${c.unread}</span>` : ""}
      </div>`
    )
    .join("");
  $$(".chat-row").forEach((row) =>
    row.addEventListener("click", () => openChat(row.dataset.id))
  );
}

$("#chat-search").addEventListener("input", renderInbox);

async function openChat(convId) {
  const conv = state.conversations.find((c) => c.id === convId);
  if (!conv) return;
  state.activeConv = conv;
  $("#chat-modal-user").textContent = conv.with_user.name;
  $("#chat-modal-item").textContent = `${conv.item.title} (${conv.item.price ?? ""}€)`;
  $("#chat-messages").innerHTML = `<div class="empty">Cargando mensajes...</div>`;
  $("#chat-modal").classList.remove("hidden");

  const data = await api(`conversations/${encodeURIComponent(convId)}`);
  if (!data.ok) {
    $("#chat-messages").innerHTML = `<div class="empty">${escapeHtml(data.error || "Error")}</div>`;
    return;
  }
  state.activeMessages = data.messages || [];
  renderMessages();
}

function renderMessages() {
  const box = $("#chat-messages");
  box.innerHTML = state.activeMessages
    .map((m) => {
      const cls = m.type !== "text" ? "sys" : m.from_self ? "me" : "them";
      return `<div class="bubble ${cls}">${escapeHtml(m.text)}</div>`;
    })
    .join("");
  box.scrollTop = box.scrollHeight;
}

$("#chat-back").addEventListener("click", () => {
  $("#chat-modal").classList.add("hidden");
  state.activeConv = null;
});

$$(".quick-replies .chip[data-text]").forEach((chip) => {
  chip.addEventListener("click", () => {
    $("#reply-input").value = chip.dataset.text;
    $("#reply-input").focus();
  });
});

$("#btn-ai-suggest").addEventListener("click", async () => {
  if (!state.activeConv) return;
  const btn = $("#btn-ai-suggest");
  btn.disabled = true;
  btn.textContent = "Pensando...";
  try {
    const data = await api(`conversations/${encodeURIComponent(state.activeConv.id)}/ai-suggest`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        item_title: state.activeConv.item.title,
        item_price: state.activeConv.item.price,
        buyer_name: state.activeConv.with_user.name,
        messages: state.activeMessages,
      }),
    });
    if (data.ok && data.suggestion) {
      $("#reply-input").value = data.suggestion;
      $("#reply-input").focus();
    } else {
      showToast(data.error || "No se pudo generar sugerencia");
    }
  } finally {
    btn.disabled = false;
    btn.textContent = "✨ Sugerir con IA";
  }
});

$("#reply-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  if (!state.activeConv) return;
  const input = $("#reply-input");
  const text = input.value.trim();
  if (!text) return;
  input.disabled = true;
  try {
    const data = await api(`conversations/${encodeURIComponent(state.activeConv.id)}/reply`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message: text }),
    });
    if (data.ok) {
      state.activeMessages.push({ text, from_self: true, type: "text", timestamp: Date.now() });
      renderMessages();
      input.value = "";
      showToast("Mensaje enviado ✓");
    } else {
      showToast(data.error || "Error enviando mensaje");
    }
  } finally {
    input.disabled = false;
    input.focus();
  }
});

// --- My Items ---
async function loadItems() {
  const box = $("#items-list");
  box.innerHTML = `<div class="empty">Cargando anuncios...</div>`;
  const data = await api("items");
  if (!data.ok) {
    box.innerHTML = `<div class="empty">${escapeHtml(data.error || "Error cargando anuncios")}</div>`;
    return;
  }
  state.items = data.items || [];
  renderItems();
}

function renderItems() {
  const q = ($("#item-search").value || "").toLowerCase().trim();
  const box = $("#items-list");
  const filtered = state.items.filter(
    (it) => !q || (it.title || "").toLowerCase().includes(q)
  );
  if (!filtered.length) {
    box.innerHTML = `<div class="empty">No hay anuncios</div>`;
    return;
  }
  box.innerHTML = filtered
    .map(
      (it) => `
      <div class="item-card" data-id="${escapeHtml(it.id)}">
        <div class="item-img-wrap">
          <img class="item-img" src="${escapeHtml(it.image_url || "./static/icon.svg")}" alt="" />
          ${it.sold ? `<span class="item-tag sold">Vendido</span>` : it.reserved ? `<span class="item-tag reserved">Reservado</span>` : ""}
        </div>
        <div class="item-body">
          <div class="item-price">${it.price ?? 0} €</div>
          <div class="item-title">${escapeHtml(it.title)}</div>
        </div>
      </div>`
    )
    .join("");
  $$(".item-card").forEach((card) =>
    card.addEventListener("click", () => openEditItem(card.dataset.id))
  );
}

$("#item-search").addEventListener("input", renderItems);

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
  $("#edit-modal").classList.remove("hidden");
}

$("#edit-back").addEventListener("click", () => {
  $("#edit-modal").classList.add("hidden");
  state.activeItem = null;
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

// --- Publish ---
$("#pub-photos").addEventListener("change", () => {
  const box = $("#pub-previews");
  box.innerHTML = "";
  Array.from($("#pub-photos").files || []).forEach((f) => {
    const img = document.createElement("img");
    img.src = URL.createObjectURL(f);
    box.appendChild(img);
  });
});

$("#publish-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const btn = $("#btn-publish");
  btn.disabled = true;
  btn.textContent = "Publicando...";
  try {
    const fd = new FormData();
    Array.from($("#pub-photos").files || []).forEach((f) => fd.append("photos", f));
    fd.append("title", $("#pub-title").value);
    fd.append("price", $("#pub-price").value);
    fd.append("condition", $("#pub-condition").value);
    fd.append("category_leaf_id", $("#pub-category").value);
    fd.append("description", $("#pub-description").value);
    fd.append("shipping_allowed", $("#pub-shipping").checked ? "true" : "false");
    fd.append("max_weight_kg", $("#pub-weight").value);

    const data = await api("items/publish", { method: "POST", body: fd });
    if (data.ok) {
      showToast("¡Artículo publicado en Wallapop! 🎉");
      $("#publish-form").reset();
      $("#pub-previews").innerHTML = "";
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

$("#btn-refresh").addEventListener("click", async () => {
  const ok = await loadStatus();
  if (ok) {
    const active = $(".tab-btn.active")?.dataset.tab;
    if (active === "chats") loadInbox();
    if (active === "items") loadItems();
  }
  showToast("Actualizado");
});

// --- Boot ---
async function bootApp() {
  const auth = await api("auth/status");
  if (auth.password_required && !auth.authenticated) {
    showLock();
    return;
  }
  showApp();
  const ok = await loadStatus();
  if (ok) {
    loadInbox();
  } else {
    switchTab("settings");
  }
}

bootApp();
