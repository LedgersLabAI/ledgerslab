// What you can ask for outside Quadrahelm's own pages: open a website, search one, or play music.
// It reads the words and checks the address. jarvis.js does the rest. Nothing here signs in,
// fills anything in or sends anything about you: it opens a page, as a bookmark would.
(() => {
  "use strict";
  // [name, other ways of saying it, its address, its search address (what you asked for goes on the end)]
  const SITES = [
    ["YouTube Music", "you ?tube music", "https://music.youtube.com/", "https://music.youtube.com/search?q="],
    ["YouTube", "you ?tube", "https://www.youtube.com/", "https://www.youtube.com/results?search_query="],
    ["Google Maps", "google maps?", "https://www.google.com/maps", "https://www.google.com/maps/search/?api=1&query="],
    ["Google News", "google news", "https://news.google.com/", "https://news.google.com/search?q="],
    ["Google Translate", "google translate", "https://translate.google.com/"],
    ["Google Drive", "(?:google|my) drive", "https://drive.google.com/", "https://drive.google.com/drive/search?q="],
    ["Google Docs", "google docs?", "https://docs.google.com/document/"],
    ["Google Sheets", "google sheets?", "https://docs.google.com/spreadsheets/"],
    ["Google Slides", "google slides?", "https://docs.google.com/presentation/"],
    ["Google Calendar", "google calendar", "https://calendar.google.com/"],
    ["Google Meet", "google meet", "https://meet.google.com/"],
    ["Google Analytics", "google analytics", "https://analytics.google.com/"],
    ["Gmail", "g ?mail|google mail", "https://mail.google.com/", "https://mail.google.com/mail/u/0/#search/"],
    ["Google", "google(?: search)?", "https://www.google.com/", "https://www.google.com/search?q="],
    ["GitHub", "git ?hub", "https://github.com/", "https://github.com/search?q="],
    ["Wikipedia", "wikipedia", "https://en.wikipedia.org/", "https://en.wikipedia.org/w/index.php?search="],
    ["Amazon", "amazon", "https://www.amazon.co.uk/", "https://www.amazon.co.uk/s?k="],
    ["eBay", "e ?bay", "https://www.ebay.co.uk/", "https://www.ebay.co.uk/sch/i.html?_nkw="],
    ["BBC News", "bbc news", "https://www.bbc.co.uk/news"],
    ["BBC Sport", "bbc sports?", "https://www.bbc.co.uk/sport"],
    ["the BBC", "bbc", "https://www.bbc.co.uk/", "https://www.bbc.co.uk/search?q="],
    ["the Guardian", "guardian", "https://www.theguardian.com/"],
    ["the Financial Times", "financial times|ft", "https://www.ft.com/", "https://www.ft.com/search?q="],
    ["Hacker News", "hacker news", "https://news.ycombinator.com/"],
    ["Reddit", "reddit", "https://www.reddit.com/", "https://www.reddit.com/search/?q="],
    ["LinkedIn", "linked ?in", "https://www.linkedin.com/"],
    ["X", "x|twitter", "https://x.com/", "https://x.com/search?q="],
    ["Facebook", "facebook", "https://www.facebook.com/"],
    ["Instagram", "instagram", "https://www.instagram.com/"],
    ["WhatsApp", "whats ?app", "https://web.whatsapp.com/"],
    ["Slack", "slack", "https://app.slack.com/client"],
    ["Notion", "notion", "https://www.notion.so/"],
    ["Figma", "figma", "https://www.figma.com/"],
    ["Trello", "trello", "https://trello.com/"],
    ["Outlook", "outlook", "https://outlook.office.com/mail/"],
    ["Netflix", "netflix", "https://www.netflix.com/", "https://www.netflix.com/search?q="],
    ["SoundCloud", "sound ?cloud", "https://soundcloud.com/", "https://soundcloud.com/search?q="],
    ["Spotify", "spotify", "https://open.spotify.com/"],
    ["Apple Music", "apple music", "https://music.apple.com/"],
    ["ChatGPT", "chat ?gpt", "https://chatgpt.com/"],
    ["Claude", "claude", "https://claude.ai/"],
    ["Gemini", "gemini", "https://gemini.google.com/"],
    ["Grok", "grok", "https://grok.com/"],
    ["Perplexity", "perplexity", "https://www.perplexity.ai/"],
    ["OpenRouter", "open ?router", "https://openrouter.ai/"],
    ["Render", "render", "https://dashboard.render.com/"],
    ["ElevenLabs", "eleven ?labs", "https://elevenlabs.io/app"],
    ["Stripe", "stripe", "https://dashboard.stripe.com/"],
    ["Etherscan", "ether ?scan", "https://etherscan.io/", "https://etherscan.io/search?q="],
    ["CoinMarketCap", "coin ?market ?cap", "https://coinmarketcap.com/"],
    ["TradingView", "trading ?view", "https://www.tradingview.com/"],
    ["Stack Overflow", "stack ?overflow", "https://stackoverflow.com/", "https://stackoverflow.com/search?q="],
  ];
  const ANY = SITES.map((s) => s[1]).join("|");
  const named = (name) => { const n = String(name || "").toLowerCase().trim().replace(/^(?:the|my) /, "").replace(/ (?:website|web ?site|site|home ?page)$/, ""); return SITES.find((s) => s[0].toLowerCase().replace(/^the /, "") === n || new RegExp(`^(?:${s[1]})$`).test(n)) || SITES.find((s) => new RegExp(`^(?:${s[1]})$`).test(String(name || "").toLowerCase().trim())) || null; };
  // An address somebody typed or said: https only, a real public name, no sign-in details and no port. A file's name is not one.
  const FILE = /\.(?:md|py|js|ts|tsx|jsx|json|html?|css|txt|csv|ya?ml|pdf|sh|sql|log|png|jpe?g|svg|zip|docx?|xlsx?|pptx?|local|localhost|internal|lan|home|test|invalid|example)$/;
  function address(text) {
    const t = String(text || "").trim().replace(/^http:\/\//i, "https://"), full = /^https:\/\//i.test(t);
    let u; try { u = new URL(full ? t : "https://" + t); } catch (_) { return null; }
    const host = u.hostname.toLowerCase();
    if (/\s/.test(t) || u.protocol !== "https:" || u.username || u.password || u.port || host.length > 100 || FILE.test(host) || !/^(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,24}$/.test(host)) return null;
    return {name: host.replace(/^www\./, ""), url: u.href};
  }
  const to = (site, what) => ({do: "site", name: site[0], url: what ? site[3] + encodeURIComponent(what) : site[2]});
  // A site by its name or address, and what to look for there. null when it isn't known or can't be searched.
  function site(name, what) {
    const s = named(name); if (s) return what && !s[3] ? null : to(s, what);
    return what ? null : ((a) => a && {do: "site", ...a})(address(name));
  }
  // `plays`: this server can find songs for the player inside Quadrahelm (song.js). Without it, the search opens beside it.
  let plays = false;
  const song = (what) => (plays ? {do: "song", find: what, say: `Finding “${what}” on YouTube.`} : {...to(named("YouTube"), what), say: `Here's “${what}” on YouTube. Press the one you want: I can't press play there yet.`});
  const asSong = (what, can) => { plays = !!can; return song(what); };

  // ---- music made here (stage-music.js): two kinds
  const CALM = "calm|calming|relaxing|relaxed|chill|chilled|chill ?out|soft|quiet|gentle|peaceful|ambient|slow|mellow|soothing|background", LIVELY = "upbeat|lively|energetic|fast|loud|happy|driving|exciting|epic|heavy|fun";
  const PLAY = new RegExp(`^(?:play|put on|start|give)(?: me| us)?(?: (?:some|a bit of|a little|something|anything|the|a|any|my))*(?: (?:really|more|nice and|nice))?(?: (${CALM}|${LIVELY}))?(?: (?:music|tunes?|songs?|sounds?|something))?(?: (?:to (relax|focus|work|concentrate|think|read)(?: to)?|for (focus|work|working|reading|thinking|relaxing)|in the background|on))?$`);
  const PLAYS = /^(?:(?:play|put on).*\b(?:music|tunes?|songs?|something|anything|some)|(?:start|give).*\b(?:music|tunes?|songs?))\b/;
  const tune = (kind) => ({do: "tune", to: kind, say: kind === "calm" ? "Here's something calm." : "Here's something livelier."});
  // Things "play" can mean on Quadrahelm's own pages, or nothing we could look for.
  const OURS = /^(?:it|that|this|them|one|again|back|next|on|off|(?:(?:the|a|my|our|this|that|last|daily|morning) )*(?:intro|brief(?:ing)?|tour|replay|history|recording|time ?machine|video|clip|message|reply|answer|voice|agents?|tasks?|runs?|game|day|week|hour|demo)s?)\b/;

  const LEAD = /^(?:(?:hey|ok|okay|please|now|so|and|then|also|just|can you|could you|would you|will you|can we|let's|lets|i want to|i want you to|i'd like to|i'd like you to|quadrahelm|jarvis)[ ,]+)+/, TAIL = /(?:[ ,]+(?:please|now|for me|thanks|thank you|quadrahelm|jarvis))+$/;
  const clean = (text) => String(text || "").replace(/\u2019/g, "'").replace(/[“”"]/g, "").replace(/\s+/g, " ").trim().replace(/[\s.,!?;:]+$/, "");
  const ON = `(?: (?:on|in|at|from|using|with) (?:the |my )?(${ANY}))`;
  const query = (x) => { const q = clean(x); return q && q.length <= 200 ? q : ""; };
  // One request, or null when it isn't one of these. `say` is the answer if it works.
  function one(text) {
    let raw = clean(text); raw = raw.charAt(0).toLowerCase() + raw.slice(1);
    for (let was = ""; was !== raw;) { was = raw; raw = clean(raw.replace(new RegExp(LEAD.source, "i"), "").replace(new RegExp(TAIL.source, "i"), "")); }
    const t = raw.toLowerCase(); let m;
    const get = (re) => raw.match(new RegExp(re, "i"));
    // Music that is on.
    if (/^(?:turn|put) (?:it|(?:the |this |that )?(?:music|song|tune|volume)) up(?: a (?:bit|little))?$|^turn up (?:the |this )?(?:music|song|tune|volume)$|^(?:a (?:bit|little) )?louder$|^(?:make )?(?:it|the music|music) (?:a (?:bit|little) )?louder$/.test(t)) return {do: "volume", by: 1, say: "Louder."};
    if (/^(?:turn|put) (?:it|(?:the |this |that )?(?:music|song|tune|volume)) down(?: a (?:bit|little))?$|^turn down (?:the |this )?(?:music|song|tune|volume)$|^(?:a (?:bit|little) )?quieter$|^(?:make )?(?:it|the music|music) (?:a (?:bit|little) )?quieter$/.test(t)) return {do: "volume", by: -1, say: "Quieter."};
    if (/^pause (?:the |this |that )?(?:music|song|tune)$/.test(t)) return {do: "pause", say: "Paused."};
    if (/^(?:resume|unpause|continue|carry on with|carry on) (?:the |this |that )?(?:music|song|tune)$/.test(t)) return {do: "resume", say: "Carrying on."};
    if (/^(?:(?:play |skip to )?(?:the )?next (?:song|track|tune|one please)|skip (?:this|that|the) (?:song|track|tune))$/.test(t)) return {do: "skip", say: "Here's the next one."};
    // Looking something up on a site.
    if ((m = get(`^(?:directions|(?:get|show|give) (?:me )?directions|how do i get|navigate) to (.+?)(?: from (.+))?$`))) return {do: "site", name: "Google Maps", url: `https://www.google.com/maps/dir/?api=1&destination=${encodeURIComponent(m[1])}${m[2] ? "&origin=" + encodeURIComponent(m[2]) : ""}`, say: `Directions to ${m[1]}, on Google Maps.`};
    const found = (name, what) => { const d = query(what) && site(name, query(what)); return d && {...d, say: `Here's ${d.name} for “${query(what)}”.`}; };
    if ((m = get(`^(?:search|look on|look in) (?:the |my )?(${ANY}) for (.+)$`))) return found(m[1], m[2]);
    if ((m = get(`^(?:open|go to) (?:the |my )?(${ANY}) and (?:search|look|find)(?: for)? (.+)$`))) return found(m[1], m[2]);
    // "Show me the failures on GitHub" is about the agents' work: the conversation answers that, so GitHub needs "search".
    if ((m = get(`^(search(?: for)?|look up|look for|find(?: me)?|show me) (.+?)${ON}$`)) && !(/^git/i.test(m[3]) && !/^search/i.test(m[1]))) return found(m[3], m[2]);
    if (!named(t) && (m = get("^google (?!is\\b|has\\b|was\\b|did\\b|and\\b|says?\\b)(.+)$"))) return found("google", m[1]);
    // Opening one.
    if ((m = get("^(?:open(?: up)?|launch|load|go to|take me to|bring up|pull up|visit)(?: the website| the site)? (.+?)(?: (?:in|on) (?:a |the |my )?(?:new )?(?:tab|window|browser|internet|web))?$"))) {
      const d = site(m[1].replace(/ dot /gi, ".").replace(/^www /i, "www."));
      return d && {...d, say: `Opening ${d.name}.`};
    }
    if ((m = t.match(/^(?:close|shut) (?:the |my |that |this )?(.+?)(?: (?:tab|window|page|site|website))?$/)) && named(m[1])) return {say: `I can't close ${named(m[1])[0]} from here: once a page is open, your browser keeps it out of my reach. Close it with its own cross.`};
    // Playing something.
    if ((m = get(`^(?:play|put on|listen to) (.+?)${ON}$`)) && !OURS.test(m[1].toLowerCase())) return /^(?:music|something|some music|songs)$/i.test(m[1]) ? ((d) => d && {...d, say: `Opening ${d.name}.`})(site(m[2])) : /^you ?tube$/i.test(m[2]) ? song(query(m[1])) : found(m[2], m[1]);
    if ((m = t.match(PLAY)) && PLAYS.test(t)) return tune(m[1] && new RegExp(`^(?:${LIVELY})$`).test(m[1]) ? "lively" : "calm");
    if ((m = get("^(?:play|put on|listen to)(?: me| us)?(?: some)? (.+)$")) && !OURS.test(m[1].toLowerCase()) && query(m[1])) return t.startsWith("put on") && !/\b(?:music|song|album|by)\b/.test(t) ? null : song(query(m[1]));
    return null;
  }
  // Each part of "open YouTube and play something calm", or null unless every part is understood, so a search for
  // "salt and pepper" stays whole. `other` reads the parts that are Quadrahelm's own, such as "show me the tasks".
  function parts(text, other = () => null) {
    const each = String(text || "").split(/\s*(?:,\s*(?:and\s+)?(?:then\s+)?|\s+and\s+(?:then\s+)?|\s+then\s+)(?=\w)/i).filter(Boolean);
    if (each.length < 2 || each.length > 4) return null;
    const all = [];
    for (const x of each) {
      const last = all[all.length - 1], bare = last && last.do === "site" && /^Opening /.test(last.say) && named(clean(x));      // "open Gmail and Slack"
      const d = bare ? {...to(bare), say: `Opening ${bare[0]}.`} : one(x) || (/\s/.test(x.trim()) ? other(x) : null);
      if (!d) return null; all.push(d);
    }
    return all.some((d) => ["site", "tune", "song"].includes(d.do)) ? {do: "several", all, say: all.map((d) => d.say).join(" ")} : null;
  }
  const read = (text, other, can) => { plays = !!can; return parts(text, other) || one(text); };
  // Opens beside Quadrahelm, so the conversation stays in view. "" when it opened, else why not. The page gets no
  // hold on this one (opener is cleared before it loads), which also means we can't close it later.
  function open(url, win = window) {
    if (!address(url)) return "address";
    const s = win.screen || {}, wide = (s.availWidth || 0) >= 1000, w = Math.round((s.availWidth || 0) / 2);
    const where = wide ? `popup,width=${w},height=${s.availHeight},left=${(s.availLeft || 0) + s.availWidth - w},top=${s.availTop || 0}` : "";
    let page = null; try { page = win.open("", "_blank", where); } catch (_) { /* as if blocked */ }
    if (!page || page.closed) return "blocked";
    page.opener = null; page.location.replace(url); return "";
  }
  const api = {read, site, song: asSong, tune, open, address, sites: SITES.map((s) => s[0])};
  if (typeof module !== "undefined") module.exports = api; else window.QuadrahelmHands = api;
})();
