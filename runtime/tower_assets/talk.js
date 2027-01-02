// What makes a spoken conversation work, kept apart from the page so it can be tested without one:
// the few words that are orders, telling Quadrahelm's own voice from yours, and hearing when you
// start and stop. Nothing here opens a microphone or sends anything.
(() => {
  "use strict";
  const plain = (t) => String(t || "").toLowerCase().replace(/\u2019/g, "'").replace(/[^a-z0-9' ]+/g, " ").replace(/\s+/g, " ").trim();
  // Its name, however the transcriber spells it: Quadraham, Quadra hem, Codraham.
  const NAME = "(?:(?:quad|cod|kod)r\\w* ?h[ae]l?m|quadra|jarvis)";
  const LEAD = "(?:(?:ok(?:ay)?|right|well|all ?right|thanks?|thank you|please|now|hey|oh|no|just|you|hang on|can you|could you|will you|that'?s (?:it|all|enough)|" + NAME + ")\\s+)*";
  const TAIL = "(?:\\s+(?:now|please|thanks?|thank you|bye|then|for now|for a (?:minute|moment|bit)|" + NAME + "))*";
  const HUSH = "(?:shut up|shut it|stop talking|stop speaking|(?:be|go|keep|stay) (?:quiet|silent))";
  const whole = (x) => new RegExp("^" + LEAD + x + TAIL + "$");
  const QUIET = [whole(HUSH), whole("(?:stop|quiet|silence|hush|shush|enough|mute)"), new RegExp("(?:^|\\s)" + HUSH + "$")];
  const OFF = [whole("(?:bye(?: bye)?|goodbye|good bye|good ?night|switch off|turn off|go to sleep|stop listening|end (?:the )?conversation|that'?s all|we'?re done|i'?m done)"), whole("(?:thanks?|thank you) that'?s all")];
  // "quiet": silent at once, still listening for its name. "off": the microphone closes. "Stop everything" is
  // neither: it goes to Quadrahelm, which asks before it stops the agents.
  const order = (text) => { const t = plain(text); return QUIET.some((r) => r.test(t)) ? "quiet" : OFF.some((r) => r.test(t)) ? "off" : ""; };
  // The words after its name or "wake up"; null when it wasn't called.
  function woken(text) {
    const m = String(text || "").match(new RegExp("\\b(?:wake up|are you there|come back|" + NAME + ")(?![\\w])[\\s,.!?]*", "i"));
    return m ? text.slice(m.index + m[0].length).replace(/^(?:please|now|wake up)\b[\s,.!?]*/i, "").trim() : null;
  }
  // Is this its own voice, picked up by the microphone? Most of the words are ones it has just said.
  function echo(text, spoken) {
    // "Call me AJ" is mostly made of the words in "I'll call you AJ", but it is never Quadrahelm that says it.
    if (["rename", "sound"].includes((about(text) || {}).do)) return false;
    // "Can you sign out for me?" shares its words with an answer about signing out, so it is never taken for its voice: see unsure().
    const leave = basic(text) || {};
    if (leave.do === "leave") return !!leave.how && within(text, spoken);
    const heard = plain(text).split(" ").filter(Boolean), own = new Set(plain(spoken).split(" "));
    return heard.length > 0 && heard.filter((w) => own.has(w)).length / heard.length > .6;
  }
  const apart = (t) => ` ${plain(t).replace(/\b(log|sign)(out|off)\b/g, "$1 $2")} `, within = (text, spoken) => apart(spoken).includes(apart(text));      // "signout" is "sign out"
  // "Sign out", just as the answer said those very words ("You don't need to sign out."): you or its own voice? Only you can say, so it asks.
  const unsure = (text, spoken) => { const b = basic(text) || {}; return b.do === "leave" && !b.how && within(text, spoken); };
  // Stopped part-way: "… improvements I want to do in Quadrahelm, my". Some words never end a sentence; others, such as "for", may end
  // a question, so they count only when the transcriber heard no end there either.
  const NEVER_LAST = /(?:^|\s)(?:and|or|but|because|if|the|a|an|my|your|our|their|um|uh|erm|i'm|we're|i want to|i need to)$/, SELDOM_LAST = /(?:^|\s)(?:so|to|of|for|with|from|into|about|than|which|when|while|where|i|is|are|was|were|like|as|at|by|in)$/;
  const unfinished = (text) => { const raw = String(text || "").trim(), t = plain(raw); return !!t && (/(?:[,:;\u2013\u2014-]|\.\.\.|\u2026)$/.test(raw) || !/[?!]$/.test(raw) && NEVER_LAST.test(t) || !/[.?!]$/.test(raw) && SELDOM_LAST.test(t)); };
  const agrees = (text) => /^(?:yes|yeah|yep|confirm|proceed|do it|go ahead|affirmative)\b/.test(plain(text));
  // The briefing's last question ("Shall we start with that?") takes only a plain yes or no, the whole of what
  // you said. Anything more, such as "please stop everything", is a request of its own: "".
  const YES = /^(?:(?:yes|yeah|yep|yup|sure|ok|okay|please|absolutely|definitely|of course|go ahead|go on|go for it|do it|do that|do so|let us|let'?s|open it|open that|show me|start with (?:it|that|the first(?: one)?)|start there|the first one|unblock it|unblock that|first|now|then|thanks|thank you|quadrahelm|jarvis)(?: |$))+$/;
  const NO = /^(?:(?:no|nope|nah|not now|not yet|not today|later|maybe later|cancel|cancel that|stop|never ?mind|leave it|skip it|ok|okay|please|for now|thanks|thank you|quadrahelm|jarvis)(?: |$))+$/;
  const reply = (text) => { const t = plain(text).trim(); if (/^(?:(?:now|first|then|thanks|thank you|quadrahelm|jarvis)(?: |$))+$/.test(t)) return "";      // neither, on their own
    return NO.test(t) && !/^(?:(?:ok|okay|please|thanks|thank you|quadrahelm|jarvis)(?: |$))+$/.test(t) ? "no" : YES.test(t) ? "yes" : ""; };
  const refuses = (text) => /^(?:no|cancel|stop|abort|never ?mind)\b/.test(plain(text));

  // What you say about yourself: what to call you, and what it knows about you. `asked` is true straight after
  // it asked for a name, when a bare "Jay" or "it's Jay" is the answer. Returns {do, name} or null.
  const NOT_A_NAME = /^(?:when|if|back|later|once|after|before|a|an|the|to|in|on|at|as|by|and|or|for|again|tomorrow|tonight|today|what|whatever|anything|something|that|this|it|me|you|yes|yeah|no|not|nothing|crazy|whenever|only|please|okay|ok|sure|working|going|here|still|just|so|very|really|sorry|now|show|open|stop|close|why|how|who|where|don't|do|wait|hello|hi|hey|thanks|brief|same|name|my|another|different|new|with|from|about|is|are|fine|good|great|never|forget|cancel|bye|quiet|give|tell|go|take|run|start|which|can|could|would|will|did|does)$/i;
  function nameIn(text) {
    let x = String(text || "").replace(/\u2019/g, "'").replace(/^[\s,.:"']+|[\s,.!?:;"']+$/g, "").replace(/^(?:the name\s+)?(?:is\s+)?(?:actually|just|simply|like)?\s*/i, "");
    // Spelt out: "V I D Y A" and "V-I-D-Y-A" are Vidya, while "M J" stays MJ.
    const spelt = x.match(/^((?:\p{L}[\s.,-]+){3,}\p{L})(?=\.?(?:[\s,!?]|$))/iu); if (spelt) { const w = spelt[1].replace(/[\s.,-]/g, "").toLowerCase(); return w[0].toUpperCase() + w.slice(1); }
    const initials = x.match(/^((?:[a-z][\s.]+){1,3}[a-z])(?=\.?(?:[\s,!?]|$))/i); if (initials) return initials[1].replace(/[\s.]/g, "").toUpperCase();    // "M. J." and "M J"
    x = x.split(/[,.!?;](?=\s)|\s+(?:please|instead|now|from now on|from here on|not|thanks|thank you|is (?:good|fine|great|better)|and|but|because|when|if|rather than|or)\b/i)[0].trim();
    const words = x.split(/\s+/);
    if (!/^\p{L}[\p{L}\p{M}'. -]{0,29}$/u.test(x) || words.length > 3 || NOT_A_NAME.test(words[0].replace(/'.+/, ""))) return "";
    return words.map((w) => w.replace(/^\p{L}/u, (c) => c.toUpperCase())).join(" ");
  }
  // The text to say aloud: the name as it sounds, wherever it stands as a word of its own.
  function sounded(text, name, as) {
    if (!name || !as) return text;
    const safe = name.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    return String(text).replace(new RegExp(`(?<![\\p{L}\\p{M}])${safe}(?![\\p{L}\\p{M}])`, "gu"), () => as);
  }
  function about(text, asked) {
    const raw = String(text || "").replace(/\u2019/g, "'").trim(), t = plain(raw), mine = "(?:my|me my) (?:nick ?|first )?name";
    const told = [...raw.matchAll(/\b(?:call me|address me as|refer to me as|(?:change|set|update) my (?:nick ?)?name (?:to|as)|my (?:nick ?|first )?name(?:'s| is| should be)|(?:prefer|like|want|rather|love) to be called|rather be called|i (?:go by|prefer(?=\s+\S+[.!?]*$)))\s+/gi)];
    for (const m of told.reverse()) {                       // the last one counts: "don't call me AJ, call me Jay"
      if (/(?:don'?t|do not|stop|never|not to|(?:what|who|how) (?:do|does|did|will|would|should|can|could|are|is)\b[^,.?!]*)\s*$/i.test(raw.slice(0, m.index))) continue;
      const name = nameIn(raw.slice(m.index + m[0].length)); if (name) return {do: "rename", name};
    }
    // How to say it: "it's pronounced Vid-yah", "say my name like Vid yah". And how to spell it: "it's spelt V I D Y A".
    const how = raw.match(/\b(?:(?:it'?s|it is|that'?s|my name(?:'s| is)?|name is) (?:actually |really )?pronounced|(?:you )?(?:pronounce|say) (?:it|that|my name)(?= (?:as|like)))\s+(?:as |like )?(.+)$/i);
    if (how) { const name = nameIn(how[1]); if (name) return {do: "sound", name}; }
    const spell = raw.match(/\b(?:spelt|spelled|spell it|spelling is)\s+(?:as |like )?(.+)$/i);
    if (spell) { const name = nameIn(spell[1]); if (name && /^(?:\p{L}[\s.,-]+){2,}\p{L}\b/u.test(spell[1].trim())) return {do: "rename", name}; }
    if (new RegExp("\\b(?:what|what's|whats|say|tell|remember|know|recall|got|forgotten|forgot|pronounce) .*?" + mine + "\\b|^(?:and )?" + mine + "$").test(t) || new RegExp("^(?:so )?(?:what is|what's|whats) (?:it )?" + mine).test(t)
      || /\bwho am i\b|\bwho i am\b|\b(?:what|who) (?:do|did|will|would|should|are|can) you (?:\w+ ){0,2}(?:call|calling|think i am)\b.*|\bwhat am i called\b|\bdo you (?:know|remember) me\b/.test(t)) return {do: "who"};
    if (/\b(?:change|update|edit|set|fix) my (?:nick ?|first )?name\b|\bcall me something else\b|\bdon'?t call me\b|\bstop calling me\b|\bwrong name\b|\bnot my name\b/.test(t)) return {do: "ask"};
    const keep = raw.trim().match(/^(?:(?:please|quadrahelm|ok|okay|and|also|can you|could you)[\s,]+)*(remember|forget)(?: about)?(?: that)?[\s,:]+(.{3,140}?)[.!?\s]*$/i);
    if (keep && !/^(?:to|when|how|what|who|why|where|it|this|me|my name|your|the last|undo)\b(?! me$)/i.test(keep[2])) {
      const all = keep[1].toLowerCase() === "forget" && /^(?:everything|all)\b/i.test(keep[2]);
      return {do: keep[1].toLowerCase(), what: all ? "everything" : keep[2].trim()};
    }
    // "Ignore issue 354", and what a microphone makes of it: "Ignore issue, Jo. 354." Only a whole sentence about one number,
    // and a word before the number is passed over only when commas and a capital set it apart as a name.
    const said = plain(raw.replace(/,\s*(\p{Lu}[\p{Ll}'-]+)[.,]\s+(?=#?\d)/u, (all, word) => (/^(?:not|no|never|except|but|only|after|before|until|unless)$/i.test(word) ? all : " ")));
    const lead = "^(?:(?:please|quadrahelm|ok|okay|no|and|just|can you|could you|i said|i told you to|you should) )*", item = "(?:(?:the )?(?:issue|task|number|ticket|bug|pr|pull request)(?: number)? )?(\\d{1,7})";
    const aside = said.match(new RegExp(lead + "(?:(?:ignore|set aside)|(?:stop|quit) (?:mentioning|bringing up|talking about|telling me about|showing me|reminding me (?:about|of))|(?:don'?t|do not|never) (?:mention|bring up|talk about|tell me about|show me|remind me (?:about|of))) " + item + "(?: (?:again|please|any ?more|for now|from now on|now|at all|ever|ok|okay))*$"));
    if (aside) return {do: "ignore", number: Number(aside[1])};
    const again = said.match(new RegExp(lead + "(?:(?:stop ignoring|don'?t ignore|do not ignore|unignore|bring back) " + item + "|bring " + item + " back)(?: (?:again|please|now|any ?more))*$"));
    if (again) return {do: "unignore", number: Number(again[1] || again[2])};
    // The whole sentence, so a request to build something that learns is not taken for the switch.
    const learn = t.match(/^(?:(?:please|quadrahelm|ok|okay|yes|can you|could you|i want you to|start|you can) )*((?:stop|don'?t|do not|never) )?(?:learn|learning) (?:things |more )?(?:about|from) me(?: (?:as we talk|by yourself|from now on|now|any ?more|please))*$/);
    if (learn) return {do: "learn", on: !learn[1]};
    if (/\bwhat (?:do|have|did|can) you (?:\w+ )?(?:know|remember|remembered|learned|learnt|learn|stored?|kept|keep|got|saved?) (?:about|on|of) me\b|\bwhat(?:'s| is) in (?:my|your) memory\b|\btell me about (?:me|myself)\b|\b(?:my|your) memory (?:of|about) me\b/.test(t)) return {do: "know"};
    if (asked) { const name = nameIn(raw.replace(/^(?:(?:no|yes|yeah|well|um+|er+|hey|actually|please|just|oh|ok|okay)[\s,.]+)*(?:it's|it is|i'm|i am|use|make it|say|try)?\s*/i, "")); if (name) return {do: "rename", name}; }
    return null;
  }

  // Hears speech start and stop from the microphone's level, against the room. While Quadrahelm is
  // talking, some of its voice leaks back into the microphone: that leak is measured, and only
  // something clearly louder, and lasting, counts as you.
  class Gate {
    constructor() { this.cut = false; this.floor = 2; this.leak = 0; this.over = 0; this.reset(); }
    reset() { this.loud = 0; this.still = 0; this.speech = false; this.length = 0; this.peak = 0; }
    limit(talking) { return talking ? Math.max(7, this.floor * 3, this.leak * 1.8) : Math.max(4, this.floor * 2.6); }
    // Call every `ms`. Returns "start" when you begin, "end" when you have finished, else "".
    step(rms, talking, ms = 50) {
      this.over = talking ? this.over + ms : 0;
      const learning = talking && this.over <= 400 && !this.speech, up = !learning && rms > this.limit(talking);
      if (!this.speech && !up) {
        if (talking) this.leak += (rms - this.leak) * (rms > this.leak ? .4 : .03);
        else { this.leak *= .995; this.floor = Math.min(6, Math.max(.5, this.floor + (rms - this.floor) * (rms > this.floor ? .03 : .2))); }
      }
      if (!this.speech) {
        this.loud = up ? this.loud + ms : Math.max(0, this.loud - ms); this.peak = up ? Math.max(this.peak, rms) : this.peak;
        if (this.loud < (talking ? 200 : 150)) return "";
        this.speech = true; this.still = 0; this.length = 0; return "start";
      }
      this.length += ms; this.still = rms > this.limit(false) ? 0 : this.still + ms;
      if (this.still < 900 && this.length < 20000) return "";
      this.cut = this.still < 900;      // still talking: twenty seconds is only as long as one recording gets
      this.reset(); return "end";
    }
    // That was its own voice after all: take the leak as at least that loud from now on.
    mistaken(peak) { this.leak = Math.max(this.leak, Math.min(30, peak || 0)); }
  }
  // Who answers: "switch to Anthropic", "use GPT", "go back to automatic". {id, name}, {id: "auto"}, {id: "ask"} when
  // no company is named, or null when it isn't about that ("send Claude to 342", "how is Grok doing").
  const MAKERS = [["anthropic", "Claude", "anthropic|anthropics|claude|claud|cloud|opus|sonnet|haiku|fable"], ["openai", "GPT", "open ?ai|chat ?gpt|gpt|g p t"], ["xai", "Grok", "x ?ai|x a i|grok|grock"], ["gemini", "Gemini", "gemini|google|deep ?mind"],
    ["deepseek", "DeepSeek", "deep ?seek"], ["mistral", "Mistral", "mistral"], ["qwen", "Qwen", "qwen|alibaba"], ["moonshot", "Kimi", "kimi|moonshot"], ["zai", "GLM", "z ?ai|glm"], ["meta", "Llama", "llama|meta"]];
  function maker(text) {
    const t = String(text || "").toLowerCase().replace(/\u2019/g, "'").replace(/[^a-z' ]+/g, " ").replace(/\s+/g, " ").trim(), verb = /\b(?:switch|change|use|using|talk|speak|chat|swap|move|put|set|pick|choose|select|go|try|want|let|give|connect|make|bring|answer)\b/;
    if (/^(?:why|how|what|who|when|which|is|are|did|does|was)\b/.test(t) && !/^(?:how about|what about)\b/.test(t)) return null;
    if (/\b(?:task|issue|pull request|agent|agents|build|review|fix|assign|send|compare|news|spend|spent|cost)\b/.test(t)) return null;
    if (/\b(?:automatic|automatically|auto)\b/.test(t) && (verb.test(t) || /\bmodel\b/.test(t) || t.split(" ").length <= 3) || /\b(?:best|right) model\b/.test(t) && verb.test(t) || /\byou (?:choose|pick|decide)\b.*\bmodel\b|\b(?:choose|pick|decide) (?:the |a )?model (?:for me|yourself)\b/.test(t)) return {id: "auto", name: "Automatic"};
    let found = null, at = -1; for (const [id, name, words] of MAKERS) for (const m of t.matchAll(new RegExp("\\b(?:" + words + ")\\b", "g"))) if (m.index > at && !/\b(?:from|not|instead of|than|stop using|off)\s+(?:\w+\s)?$/.test(t.slice(0, m.index))) { at = m.index; found = {id, name}; }
    if (found && (verb.test(t) || /\bmodel\b|\b(?:how|what) about\b|\binstead\b/.test(t) || t.split(" ").length <= 2)) return found;
    if (!found && /\b(?:switch|change|swap)\b(?: \w+){0,3} (?:models?|llm|ai)\b/.test(t)) return {id: "ask"};
    return null;
  }
  // Clear words for moving about, from any screen: {do, to, say} or null. Only a plain "open the ledger" counts.
  // "Show me why 34 is blocked" and anything longer goes to the conversation.
  const ALSO = {ledger: "ledger|spending|spend|costs?|money", tasks: "work|tasks?|all work", qa: "qa|q a|qa reviews?|reviews?|quality", prs: "prs?|p rs?|pull requests?", replay: "history|replay", agents: "agents?|team|workforce", controls: "safety|controls?|stop switches", projects: "projects?|repositories|repos",
    "needs-you": "needs me|what needs me|what needs you|decisions?", learning: "learning|lessons", deploy: "deploy|live map", map: "agent map|map", log: "log|what you did|what did you do|your changes", more: "all screens|all the screens|every screen|menu|more", performance: "performance", memory: "memory|collective memory", settings: "settings?|preferences", guide: "guide|help|help page",
    merge: "ready to merge|merge list", behind: "behind the scenes|background jobs?", admin: "admin|administration|control cent(?:re|er)|kill switch(?: panel)?", newtask: "new task|new task page", command: "conversation|our conversation|chat"};
  // "Close …", when it can only mean what is open: "the screen", "that task panel", "everything", or a screen by name.
  // "Close the task", "close 34" and "close the pull request" are about the work itself, and "shut everything down"
  // is about stopping it: neither is taken here.
  const OPEN = /^(?:(?:the|this|that|my|our|your|these|those|all|any|an?|every|whole|other|current|open) )*(?:(.+) )?(?:screens?|pages?|panels?|windows?|tabs?|pop ?ups?)$/, BARE = ["ledger", "settings", "guide", "log", "replay", "journal", "performance", "map", "you", "more", "tour", "admin"];
  function shuts(t, screens) {
    const m = t.match(/^(close|hide|dismiss|shut|minimi[sz]e|exit|leave|get (?:rid|out) of)(?: out of)? (.+)$/); if (!m) return false;
    const plainly = /^(?:close|hide|dismiss)$/.test(m[1]), open = m[2].match(OPEN), name = open ? open[1] || "" : m[2].replace(/^(?:the|this|that|my|our) /, "");
    if (!open && !plainly) return false;
    if (open ? !name || /^(?:task|issue|pr|p r|pull request|agent|project)(?: (?:number )?\d{1,6})?$/.test(name) : /^(?:everything|all|it all|all of (?:it|them)|them all)$/.test(name)) return true;
    return Object.keys(screens).some((k) => (open || BARE.includes(k)) && (plain(screens[k]) === name || k === name || !!ALSO[k] && new RegExp(`^(?:${ALSO[k]})$`).test(name)));
  }
  // Home, however it is put: "take me home", "go to home screen", "open the main page", "close this and go home".
  const HOME = /^(?:(?:close|hide|leave) (?:it|this|that|everything|(?:the|this) (?:screen|page|window)) and )?(?:(?:go|navigate|take me|bring me|get me|send me|head|return|come|jump|switch|move)(?: back| over)?(?: to)?|back(?: to)?|open(?: up)?|show(?: me)?|see|view)? ?(?:the |my |your )?(?:home ?(?:screen|page|view)?|(?:main|start|front) ?(?:screen|page|view))$/;
  // "Don't go to admin, go to home screen", "home screen, not the admin page": only the home half is the order.
  const ADMIN = "(?:the )?(?:admin|control cent(?:re|er))(?: (?:page|screen|panel))?", NOT_ADMIN = new RegExp(`^(?:not|don't|do not|never)(?: (?:go|open|show|take me))?(?: me)?(?: to)? ${ADMIN} |^(?:close|leave|exit|quit) ${ADMIN} (?:and )?|(?: and)? (?:not|instead of|rather than|from|out of)(?: to)? ${ADMIN}$`, "g");
  function place(text, screens) {
    const t = plain(text).replace(new RegExp("^(?:(?:hey|no|" + NAME + "|ok|okay|please|now|so|and|can you|could you|would you|will you|let's|lets|i want to|i want you to|i need to|i'd like to|i said|just|can we|could we) )+"), "").replace(/(?: (?:please|now|for me|again|thanks|thank you))+$/, "");
    if (/^(?:(?:go|move|take me|skip) )?(?:to )?(?:the )?next(?: (?:one|screen|page))?$/.test(t)) return {do: "turn", by: 1, say: "Here's the next one."};
    if (/^(?:(?:go|move|take me|skip) )?(?:to )?(?:the )?(?:previous|last)(?: (?:one|screen|page))$|^previous$/.test(t)) return {do: "turn", by: -1, say: "Here's the one before."};
    if (HOME.test(t.replace(NOT_ADMIN, "")) || shuts(t, screens)) return {do: "home", say: "Here's everything."};
    if (/^(?:close(?: (?:it|(?:this|that)(?: one)?))?|(?:go )?(?:back )?home|go back|back|(?:take me|go) (?:back )?to (?:the )?(?:home|start|main|globe)(?: ?screen| page)?|(?:show me )?everything(?: again)?|(?:leave|end|stop|exit) focus)$/.test(t)) return {do: "home", say: "Here's everything."};
    if (/^(?:(?:switch|change|go|turn)(?: it| this)? (?:to |on )?|use |make it |turn on )(?:the )?(light|dark)(?: mode| theme)?$|^(?:light|dark) (?:mode|theme)$/.test(t)) return {do: "theme", to: t.match(/light|dark/)[0], say: `Done. It's in ${t.match(/light|dark/)[0]} mode now.`};
    if (/^(?:(?:match|follow|use|(?:switch|change|go)(?: it)?(?: back)? to) (?:my |the )?(?:system|device)(?:'s)?(?: (?:theme|mode|appearance|settings?))?)$/.test(t)) return {do: "theme", to: "system", say: "Done. Light or dark now follows your device."};
    const m = t.match(/^(focus on|open(?: up)?|show(?: me)?|go to|take me to|bring up|pull up|see|view)(?: the| my| our)? (.+?)(?: (?:screen|page|panel|window))?$/); if (!m) return null;
    const named = m[2].replace(/^(?:the|my|our) /, ""), to = Object.keys(screens).find((k) => plain(screens[k]) === named || k === named || (ALSO[k] && new RegExp(`^(?:${ALSO[k]})$`).test(named)));
    if (!to) return null;
    return m[1] === "focus on" ? {do: "focus", to, say: `Just ${screens[to]}. Say “show me everything” to come back.`} : {do: "place", to, say: `Here's ${screens[to]}.`};
  }
  // Signing out, the whole of what you said: "can you sign out for me?", "log me out of here". "Sign off" may mean approve.
  const LEAVE = new RegExp("^(?:(?:go ahead and|i need to|let me|i want you to) )?(?:(?:log|sign)(?: me| us)? ?out|log(?: me)? off)(?: (?:of|from) (?:here|this|it|" + NAME + "|(?:the |this |my )?(?:site|app|page|platform|account|session)))?$");
  // The switches in Settings, by the names they have there.
  const SWITCHES = [["speakAll", "(?:read|reading|speak|speaking)(?: out)? (?:every|all(?: the| your| of your)?|your) (?:reply|replies|answers?)(?: to me)?(?: (?:aloud|out loud))?"], ["dailyBrief", "(?:daily|morning) brief(?:ing)?"],
    ["introMusic", "(?:intro music|music in the intro)"], ["intro", "(?:talking )?intro"], ["wake", "wake ?word"]];
  function flip(t) {
    for (const [name, x] of SWITCHES) {
      const is = (r) => new RegExp(`^(?:${r})$`).test(t), to = (w) => `(?:turn|switch) ${w} (?:the |my )?${x}|(?:turn|switch) (?:the |my )?${x} ${w}|(?:the |my )?${x} ${w}`;
      if (is(`${to("on")}|enable (?:the |my )?${x}`) || name === "speakAll" && is(x)) return {do: "switch", name, on: true};
      if (is(`${to("off")}|(?:disable|no|no more) (?:the |my )?${x}`) || name === "speakAll" && is(`(?:stop|don't|do not) ${x}`)) return {do: "switch", name, on: false};
    }
    return null;
  }
  // Orders that must work whether or not a model answers: {do: quiet | bye | leave | music | switch | intro | away | here | tour | who | record, ...} or null.
  function basic(text) {
    const what = order(text); if (what) return {do: what === "off" ? "bye" : "quiet"};
    const t = plain(text).replace(/^(?:(?:quadrahelm|jarvis|ok|okay|please|now|so|and|can you|could you|would you|will you|can i|can we|could we|i want to|i'd like to|just) )+/, "").replace(/(?: (?:please|now|again|for me|thanks|thank you))+$/, "").replace(new RegExp("^(?:hey )?" + NAME + " (?:(?:please|can you|could you) )*"), "");
    if (LEAVE.test(t)) return {do: "leave"};
    if (/^(?:how|where) (?:do|can|would|should) (?:i|you|we) (?:log|sign) ?out$/.test(t)) return {do: "leave", how: true};
    // The music, by any of its usual orders. "No intro music" leaves it out from now on.
    const tune = "(?:(?:the|that|this|your|any) )?(intro |entrance |background )?(?:music|song|tune)";
    const off = t.match(new RegExp(`^(?:(?:switch|turn|shut) ${tune} off|(?:switch|turn|shut) off ${tune}|(?:stop|mute|kill|cut|end|silence|quiet|lose)(?: playing)? ${tune}|(?:no|no more|without) ${tune}|${tune} off)$`));
    if (off) return {do: "music", intro: off.slice(1).some((x) => x === "intro " || x === "entrance ")};
    const set = flip(t); if (set) return set;
    if (/^(?:play|replay|run|start|show(?: me)?) (?:the |that )?(?:talking )?intro$/.test(t)) return {do: "intro"};
    if (/^(?:open(?: up)?|show(?: me)?|go to|take me to|bring up|pull up|see|view) (?:the )?classic (?:tables?|view|page)(?: (?:screen|page))?$/.test(t)) return {do: "away", to: "/tower"};
    if (/^(?:(?:wake up|are you there|come back|hello|hi|hey)(?: (?:quadrahelm|jarvis))?)$/.test(t)) return {do: "here"};
    if (/^(?:(?:take|start|show|give|replay|play|do|open|begin)(?: me)? (?:the |a )?(?:first visit )?tour|show me (?:a)?round|tour)$/.test(t)) return {do: "tour"};
    if (/^(?:(?:which|what) (?:ai |language )?model (?:are you (?:using|on|running)|is (?:this|that|answering|it)|do you use)|(?:who|what) is answering(?: me)?)$/.test(t)) return {do: "who"};
    const m = t.match(/^(?:open|show(?: me)?|go to|take me to|bring up|pull up|see|view) (?:the )?(task|issue|pr|pull request|p r)(?: number)? (\d{1,6})$/);
    return m ? {do: "record", kind: /^(?:task|issue)$/.test(m[1]) ? "task" : "pr", number: Number(m[2])} : null;
  }
  const api = {basic, place, maker, makers: MAKERS.map(([id, name]) => ({id, name})), order, woken, echo, unsure, unfinished, agrees, refuses, reply, about, nameIn, sounded, Gate};
  if (typeof module !== "undefined") module.exports = api; else window.QuadrahelmTalk = api;
})();
