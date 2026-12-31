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
  const OFF = [whole("(?:bye(?: bye)?|goodbye|good bye|good ?night|log ?out|sign ?out|switch off|turn off|go to sleep|stop listening|end (?:the )?conversation|that'?s all|we'?re done|i'?m done)"), whole("(?:thanks?|thank you) that'?s all")];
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
    const heard = plain(text).split(" ").filter(Boolean), own = new Set(plain(spoken).split(" "));
    return heard.length > 0 && heard.filter((w) => own.has(w)).length / heard.length > .6;
  }
  const agrees = (text) => /^(?:yes|yeah|yep|confirm|proceed|do it|go ahead|affirmative)\b/.test(plain(text));
  const refuses = (text) => /^(?:no|cancel|stop|abort|never ?mind)\b/.test(plain(text));

  // Hears speech start and stop from the microphone's level, against the room. While Quadrahelm is
  // talking, some of its voice leaks back into the microphone: that leak is measured, and only
  // something clearly louder, and lasting, counts as you.
  class Gate {
    constructor() { this.floor = 2; this.leak = 0; this.over = 0; this.reset(); }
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
      this.reset(); return "end";
    }
    // That was its own voice after all: take the leak as at least that loud from now on.
    mistaken(peak) { this.leak = Math.max(this.leak, Math.min(30, peak || 0)); }
  }
  const api = {order, woken, echo, agrees, refuses, Gate};
  if (typeof module !== "undefined") module.exports = api; else window.QuadrahelmTalk = api;
})();
