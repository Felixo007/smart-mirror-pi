"use strict";
(() => {
  const $ = (id) => document.getElementById(id);
  let locale = "de-DE";
  let timezone = "Europe/Berlin";
  let lastGood = 0;
  let expiresAt = 0;
  let pending = false;
  let displayName = null;
  let generation = 0;
  let activeController = null;
  let clockFormatter;
  let dateFormatter;
  const descriptions = new Map([
    [0,"Klar"],[1,"Überwiegend klar"],[2,"Teilweise bewölkt"],[3,"Bedeckt"],
    [45,"Nebel"],[48,"Nebel mit Reif"],[51,"Leichter Nieselregen"],[53,"Nieselregen"],
    [55,"Starker Nieselregen"],[56,"Gefrierender Nieselregen"],[57,"Gefrierender Nieselregen"],
    [61,"Leichter Regen"],[63,"Regen"],[65,"Starker Regen"],[66,"Gefrierender Regen"],
    [67,"Gefrierender Regen"],[71,"Leichter Schneefall"],[73,"Schneefall"],[75,"Starker Schneefall"],
    [77,"Schneegriesel"],[80,"Regenschauer"],[81,"Regenschauer"],[82,"Starke Regenschauer"],
    [85,"Schneeschauer"],[86,"Starke Schneeschauer"],[95,"Gewitter"],[96,"Gewitter mit Hagel"],
    [99,"Gewitter mit Hagel"]
  ]);
  function formatters() {
    try {
      clockFormatter = new Intl.DateTimeFormat(locale, {timeZone:timezone,hour:"2-digit",minute:"2-digit",second:"2-digit",hourCycle:"h23"});
      dateFormatter = new Intl.DateTimeFormat(locale, {timeZone:timezone,weekday:"long",day:"numeric",month:"long"});
    } catch (_) {
      locale = "de-DE"; timezone = "Europe/Berlin";
      clockFormatter = new Intl.DateTimeFormat(locale,{timeZone:timezone,hour:"2-digit",minute:"2-digit",second:"2-digit",hourCycle:"h23"});
      dateFormatter = new Intl.DateTimeFormat(locale,{timeZone:timezone,weekday:"long",day:"numeric",month:"long"});
    }
  }
  function clock() {
    const now = new Date();
    const parts = Object.fromEntries(clockFormatter.formatToParts(now).map((part)=>[part.type,part.value]));
    $("time").textContent = `${parts.hour}:${parts.minute}`;
    $("seconds").textContent = parts.second;
    $("date").textContent = dateFormatter.format(now);
    $("time").dateTime = now.toISOString();
    if (displayName) {
      const hour = Number(parts.hour);
      const salutation = hour < 5 ? "Hallo" : hour < 11 ? "Guten Morgen" : hour < 18 ? "Guten Tag" : "Guten Abend";
      $("greeting").textContent = `${salutation}, ${displayName}.`;
    }
  }
  function clearPersonal() {
    displayName = null;
    $("personal").hidden = true;
    $("events").replaceChildren();
    $("tasks").replaceChildren();
    $("greeting").textContent = "Schön, dass du da bist.";
  }
  function offline(message = "Verbindung unterbrochen · Gastansicht") {
    clearPersonal();
    $("weather").hidden = true;
    $("weather-status").hidden = true;
    $("status").textContent = message;
    document.body.classList.add("offline");
  }
  function profileValid(profile) {
    return profile && typeof profile.display_name === "string" && profile.display_name.length <= 60 &&
      Array.isArray(profile.events) && profile.events.length <= 8 &&
      profile.events.every(event => event && typeof event.time === "string" && typeof event.title === "string") &&
      Array.isArray(profile.tasks) && profile.tasks.length <= 8 && profile.tasks.every(task=>typeof task === "string");
  }
  function render(state, requestedAt) {
    if (!state || typeof state.generated_at !== "number" || typeof state.valid_for_ms !== "number" ||
        !state.recognition || typeof state.recognition.status !== "string") throw new Error("Invalid state");
    // Freshness is measured from request start, so a delayed response cannot renew old content.
    const lifetime = Math.min(2200, Math.max(0, state.valid_for_ms));
    if (performance.now() - requestedAt >= lifetime) throw new Error("Stale response");
    clearPersonal();
    lastGood = performance.now();
    expiresAt = requestedAt + lifetime;
    document.body.classList.remove("offline");
    $("demo").hidden = state.demo !== true;
    $("status").textContent = String(state.recognition.message || "Gastansicht");
    if (state.mirror && (locale !== state.mirror.locale || timezone !== state.mirror.timezone)) {
      locale = state.mirror.locale; timezone = state.mirror.timezone; formatters();
    }
    if (state.recognition.status === "recognized" && profileValid(state.profile)) {
      displayName = state.profile.display_name;
      for (const event of state.profile.events) {
        const item = document.createElement("li");
        const at = document.createElement("span");
        const title = document.createElement("span");
        at.className = "event-time"; at.textContent = event.time;
        title.className = "event-title"; title.textContent = event.title;
        item.append(at,title); $("events").append(item);
      }
      for (const task of state.profile.tasks) {
        const item = document.createElement("li"); item.textContent = task; $("tasks").append(item);
      }
      $("events-empty").hidden = state.profile.events.length !== 0;
      $("tasks-empty").hidden = state.profile.tasks.length !== 0;
      $("personal").hidden = false;
    }
    const weather = state.weather;
    const hasWeather = weather && Number.isFinite(weather.temperature) && Number.isFinite(weather.apparent_temperature);
    $("weather").hidden = !hasWeather;
    $("weather-status").hidden = !state.weather_enabled || Boolean(hasWeather);
    if (hasWeather) {
      $("weather-location").textContent = weather.label;
      $("weather-temperature").textContent = Math.round(weather.temperature);
      $("weather-description").textContent = descriptions.get(weather.code) || "Aktuelles Wetter";
      $("weather-feels").textContent = `Gefühlt ${Math.round(weather.apparent_temperature)} °C`;
      const observed = new Date(String(weather.observed_at).replace(/Z$/, "") + "Z");
      $("weather-updated").textContent = Number.isNaN(observed.getTime()) ? "" :
        `Stand ${new Intl.DateTimeFormat(locale,{timeZone:timezone,hour:"2-digit",minute:"2-digit"}).format(observed)} Uhr`;
    }
    clock();
  }
  async function poll() {
    if (pending || document.hidden) return;
    pending = true;
    const thisGeneration = generation;
    const requestedAt = performance.now();
    const controller = new AbortController();
    activeController = controller;
    const timeout = setTimeout(()=>controller.abort(), 1400);
    try {
      const response = await fetch("/api/state",{cache:"no-store",credentials:"omit",signal:controller.signal});
      if (!response.ok) throw new Error("Unavailable");
      const state = await response.json();
      if (thisGeneration !== generation || document.hidden) return;
      render(state, requestedAt);
    } catch (_) {
      if (thisGeneration === generation) offline();
    } finally {
      clearTimeout(timeout);
      if (activeController === controller) activeController = null;
      pending = false;
    }
  }
  function suspend() {
    generation += 1; expiresAt = 0;
    if (activeController) activeController.abort();
    offline("Gastansicht · Verbindung wird geprüft");
  }
  document.addEventListener("visibilitychange",()=>{suspend(); if(!document.hidden) poll();});
  window.addEventListener("pagehide",suspend);
  window.addEventListener("pageshow",()=>{suspend(); poll();});
  window.addEventListener("offline",()=>{suspend(); offline();});
  formatters(); clock(); poll();
  setInterval(clock,250);
  setInterval(poll,700);
  setInterval(()=>{if(lastGood && performance.now() >= expiresAt) offline();},100);
})();
