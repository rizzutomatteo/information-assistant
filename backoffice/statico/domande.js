"use strict";

(() => {
  const $ = (selettore) => document.querySelector(selettore);
  const dataOra = new Intl.DateTimeFormat("it-IT", {
    timeZone: "Europe/Rome",
    dateStyle: "short",
    timeStyle: "short",
  });
  const motivi = {
    risposta_preimpostata: "Risposta preimpostata",
    fuori_ambito: "Fuori ambito Velaria",
    nessuna_fonte: "Fonti insufficienti",
    gestionale_non_disponibile: "Dati della polizza indisponibili",
    errore_servizio: "Errore del servizio",
    risposta_assente: "Risposta assente",
  };
  let revisione = 0;
  let primaDi = null;

  function errore(testo = "") {
    $("#errore").textContent = testo;
    $("#errore").hidden = !testo;
  }

  function disconnesso() {
    revisione++;
    primaDi = null;
    $("#elenco").replaceChildren();
    $("#vuoto").hidden = true;
    $("#altre").hidden = true;
    $("#lavoro").hidden = true;
    $("#accesso").hidden = false;
  }

  async function api(url, corpo) {
    const r = await fetch(url, corpo === undefined ? undefined : {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(corpo),
    });
    if (!r.ok) {
      const dettaglio = (await r.json().catch(() => ({}))).detail;
      const e = new Error(typeof dettaglio === "string" ? dettaglio : "Registro non disponibile.");
      e.status = r.status;
      throw e;
    }
    return r.status === 204 ? null : r.json();
  }

  function riga(domanda) {
    const elemento = document.createElement("li");
    const metadati = document.createElement("div");
    metadati.className = "domanda-meta";
    const motivo = document.createElement("span");
    motivo.className = "stato";
    motivo.dataset.motivo = domanda.motivo;
    motivo.textContent = motivi[domanda.motivo] || domanda.motivo;
    const data = document.createElement("time");
    data.dateTime = domanda.registrata_il;
    data.textContent = dataOra.format(new Date(domanda.registrata_il));
    metadati.append(motivo, data);
    const testo = document.createElement("p");
    testo.lang = domanda.lingua;
    testo.textContent = domanda.domanda;
    elemento.append(metadati, testo);
    return elemento;
  }

  async function carica(cursore = null) {
    const corrente = ++revisione;
    errore();
    $("#aggiorna").disabled = $("#altre").disabled = true;
    $("#stato").textContent = "Caricamento…";
    const params = new URLSearchParams();
    if (cursore !== null) params.set("prima_di", cursore);
    try {
      const { domande, prima_di } = await api("/api/chat/senza-risposta?" + params);
      if (corrente !== revisione) return;
      $("#accesso").hidden = true;
      $("#lavoro").hidden = false;
      const elenco = $("#elenco");
      const righe = domande.map(riga);
      if (cursore === null) elenco.replaceChildren(...righe);
      else elenco.append(...righe);
      primaDi = prima_di;
      $("#altre").hidden = primaDi === null;
      $("#vuoto").hidden = elenco.childElementCount > 0;
      $("#stato").textContent = elenco.childElementCount
        ? elenco.childElementCount + (elenco.childElementCount === 1 ? " domanda" : " domande")
        : "";
    } catch (e) {
      if (corrente !== revisione) return;
      if (e.status === 401) disconnesso();
      else errore(e.message);
      $("#stato").textContent = "";
    } finally {
      if (corrente === revisione) $("#aggiorna").disabled = $("#altre").disabled = false;
    }
  }

  $("#login").addEventListener("submit", async (e) => {
    e.preventDefault();
    const pulsante = e.target.querySelector("button");
    pulsante.disabled = true;
    errore();
    try {
      await api("/api/accesso", Object.fromEntries(new FormData(e.target)));
      e.target.reset();
      $("#accesso").hidden = true;
      $("#lavoro").hidden = false;
      await carica();
    } catch (erroreAccesso) {
      errore(erroreAccesso.message);
    } finally {
      pulsante.disabled = false;
    }
  });
  $("#aggiorna").addEventListener("click", () => carica());
  $("#altre").addEventListener("click", () => { if (primaDi !== null) carica(primaDi); });
  $("#esci").addEventListener("click", async () => {
    try {
      await api("/api/uscita", {});
      disconnesso();
      errore();
      $("#login input").focus();
    } catch (e) {
      if (e.status === 401) disconnesso();
      else errore(e.message);
    }
  });
  carica();
})();
