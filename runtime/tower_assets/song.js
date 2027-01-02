// YouTube's own player, in a panel over Quadrahelm. YouTube's rules for it: always in view, nothing on top of it, at
// least 200 by 200, and one at a time. It is told what to do by messages, so none of YouTube's code runs in this page.
(() => {
  "use strict";
  const AT = "https://www.youtube.com";
  // `app`: {volume() -> 0 to 100, asked for ten times a second, or null to wait silently; ended(why)}.
  function play(videos, app) {
    const ids = videos.map((v) => v.id).filter((id) => /^[\w-]{11}$/.test(id)); if (!ids.length) return null;
    const el = (tag, set, ...kids) => { const e = Object.assign(document.createElement(tag), set); e.append(...kids); return e; };
    const frame = el("iframe", {title: "YouTube player", allow: "autoplay; encrypted-media; fullscreen", referrerPolicy: "strict-origin-when-cross-origin"});
    // The full youtube.com player, not its cookie-free twin, which never knows that you pay for Premium.
    frame.src = `${AT}/embed/${ids[0]}?${new URLSearchParams({autoplay: 1, playsinline: 1, rel: 0, enablejsapi: 1, origin: location.origin, ...(ids.length > 1 ? {playlist: ids.slice(1).join(",")} : {})})}`;
    const name = el("b", {textContent: videos[0].title || "YouTube"}), close = el("button", {type: "button", textContent: "Close", onclick: () => end("")});
    const box = el("section", {id: "song"}, el("header", {}, name, close), frame); box.setAttribute("aria-label", "Playing from YouTube");
    let over = false, ready = false, level = -1, held = false, paused = false, began = false;
    const send = (func, ...args) => { if (frame.contentWindow) frame.contentWindow.postMessage(JSON.stringify({event: "command", func, args}), AT); };
    function heard(e) {
      if (e.origin !== AT || e.source !== frame.contentWindow) return;
      let d; try { d = typeof e.data === "string" ? JSON.parse(e.data) : e.data; } catch (_) { return; }
      if (!d) return; ready = true;
      const info = d.info && typeof d.info === "object" ? d.info : {}, now = d.event === "onStateChange" ? d.info : info.playerState;
      if (info.videoData && info.videoData.title) name.textContent = String(info.videoData.title).slice(0, 120);
      if (now === 1) { began = true; if (!held) paused = false; } else if (now === 2 && !held) paused = true;      // you may press its own buttons too
      if (d.event === "onError") { if (ids.length > 1 && !began) { ids.shift(); send("nextVideo"); } else end("YouTube wouldn't play that one here."); }
    }
    const tick = setInterval(() => {
      if (!ready) { if (frame.contentWindow) frame.contentWindow.postMessage(JSON.stringify({event: "listening", id: "song"}), AT); return; }
      const want = app.volume();
      if (want == null) { if (!held && !paused) { held = true; send("pauseVideo"); } return; }
      if (held) { held = false; send("playVideo"); }
      if (Math.round(want) !== level) { level = Math.round(want); send("setVolume", level); }
    }, 100);
    function end(why) { if (over) return; over = true; clearInterval(tick); window.removeEventListener("message", heard); box.remove(); app.ended(why); }
    window.addEventListener("message", heard); document.body.append(box);
    return {end, next: () => send("nextVideo"), pause: () => { paused = true; held = false; send("pauseVideo"); }, resume: () => { paused = false; send("playVideo"); }, on: () => !over && !paused && !held};
  }
  window.QuadrahelmSong = {play};
})();
