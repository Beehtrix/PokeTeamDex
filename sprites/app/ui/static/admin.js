// Admin UI (#359). Pages only read; every change goes to the admin API
// (/v1/admin) with the session cookie and the X-Admin-UI header, then the
// panel reloads through htmx.
"use strict";

(function () {
  function toast(text, isError) {
    const el = document.getElementById("toast");
    if (!el) return;
    el.textContent = text;
    el.classList.toggle("error", !!isError);
    el.hidden = false;
    clearTimeout(el._timer);
    el._timer = setTimeout(() => { el.hidden = true; }, isError ? 8000 : 4000);
  }

  // Calls the admin API; returns the JSON body or throws an Error with the
  // API's message. A lapsed session goes back to the sign-in page.
  async function api(method, path, body) {
    const init = { method, headers: { "X-Admin-UI": "1" }, credentials: "same-origin" };
    if (body !== undefined) {
      init.headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(body);
    }
    const resp = await fetch(path, init);
    let data = null;
    try { data = await resp.json(); } catch (_) { /* not JSON */ }
    if (resp.status === 401 || resp.status === 403) {
      window.location = "/admin/login?next=" + encodeURIComponent(location.pathname + location.search);
      throw new Error("Signed out");
    }
    if (!resp.ok) {
      const detail = data && data.detail;
      throw new Error(typeof detail === "string" ? detail : "HTTP " + resp.status);
    }
    return data;
  }

  function panel() { return document.getElementById("panel"); }

  function reloadPanel() {
    const p = panel();
    if (p && window.htmx) {
      return htmx.ajax("GET", p.dataset.reload, { target: "#panel", swap: "outerHTML" });
    }
    location.reload();
  }

  function flushNote(data) {
    return data && data.cache_flush ? " The API's cache: " + data.cache_flush + "." : "";
  }

  function pinsPath(field, gen, key) {
    key = encodeURIComponent(key || panel().dataset.key);
    return "/v1/admin/pokemon/" + key + "/pins/" + encodeURIComponent(field) + (gen ? "?gen=" + gen : "");
  }

  // ── pin dialog ──
  let pending = null;

  document.addEventListener("click", async (event) => {
    const thumb = event.target.closest("button.thumb");
    if (thumb && panel()) {
      const dialog = document.getElementById("pin-dialog");
      pending = { field: thumb.dataset.field, source: thumb.dataset.source, path: thumb.dataset.path };
      document.getElementById("pin-img").src = thumb.dataset.url;
      document.getElementById("pin-img").className = thumb.classList.contains("pixel") ? "pixel" : "";
      document.getElementById("pin-file").textContent = pending.source + "/" + pending.path;
      document.getElementById("pin-field").textContent = pending.field;
      document.getElementById("pin-error").hidden = true;
      const form = document.getElementById("pin-form");
      form.elements.note.value = "";
      form.querySelector('input[name="gen"][value="0"]').checked = true;
      dialog.showModal();
      return;
    }
    const unpin = event.target.closest("button.unpin");
    if (unpin) {
      unpin.disabled = true;
      try {
        const gen = Number(unpin.dataset.gen) || 0;
        const data = await api("DELETE", pinsPath(unpin.dataset.field, gen, unpin.dataset.key));
        toast("Unpinned " + (unpin.dataset.key ? unpin.dataset.key + " " : "") + unpin.dataset.field + "." + flushNote(data));
        await reloadPanel();
      } catch (err) {
        toast("Couldn't unpin: " + err.message, true);
        unpin.disabled = false;
      }
    }
  });

  // List filters: a changed select or checkbox applies at once.
  document.addEventListener("change", (event) => {
    if (event.target.matches("[data-autosubmit]")) event.target.form.requestSubmit();
  });

  document.addEventListener("submit", async (event) => {
    if (event.target.id !== "pin-form") return;
    const form = event.target;
    if (event.submitter && event.submitter.value === "cancel") return; // closes the dialog
    event.preventDefault();
    if (!pending) return;
    const save = document.getElementById("pin-save");
    const error = document.getElementById("pin-error");
    const gen = Number(form.elements.gen.value) || 0;
    save.disabled = true;
    try {
      const data = await api("PUT", pinsPath(pending.field, gen),
        { source: pending.source, path: pending.path, note: form.elements.note.value.trim() });
      document.getElementById("pin-dialog").close();
      toast("Pinned " + pending.field + (gen ? " for gen " + gen : "") + "." + flushNote(data));
      await reloadPanel();
    } catch (err) {
      error.textContent = err.message;
      error.hidden = false;
    } finally {
      save.disabled = false;
    }
  });
})();
