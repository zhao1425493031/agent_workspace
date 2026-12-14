/* Pace network chunks independently of transport batching; never split Unicode characters. */
(() => {
  window.createSmoothStream = ({onText, request = requestAnimationFrame, cancel = cancelAnimationFrame,
    now = () => performance.now(), instant = () => false} = {}) => {
    let target = [], shown = 0, frame = null, previous = 0, credit = 0, done = null, rate = 90;
    const notify = () => onText(target.slice(0, shown).join(""));
    function tick(timestamp) {
      frame = null;
      const remaining = target.length - shown;
      const elapsed = Math.min(50, Math.max(0, timestamp - previous));
      previous = timestamp;
      // Catch up large provider bursts without adding a long artificial wait.
      credit += elapsed * rate / 1000;
      const count = instant() ? remaining : Math.min(remaining, Math.floor(credit));
      if (count > 0) { shown += count; credit = Math.max(0, credit - count); notify(); }
      if (shown < target.length) frame = request(tick);
      else { rate=90; if (done) { const callback = done; done = null; callback(); } }
    }
    function start() {
      if (frame == null && shown < target.length) { previous = now(); frame = request(tick); }
    }
    return {
      append(text) { target.push(...Array.from(text || "")); rate=Math.max(rate,(target.length-shown)/1.2);start(); },
      replace(text) {
        const next = Array.from(text || "");
        const visible = target.slice(0, shown).join("");
        target = next;
        if (!text.startsWith(visible)) { shown = 0; credit = 0; notify(); }
        shown = Math.min(shown, target.length);rate=Math.max(rate,(target.length-shown)/1.2); start();
      },
      finish(callback) { done = callback; if (shown === target.length) { done = null; callback(); } else start(); },
      reset() { if (frame != null) cancel(frame); frame = null; target = []; shown = 0; credit = 0; done = null;rate=90; },
      value() { return target.join(""); },
      pending() { return target.length - shown; },
      flush() { if (frame != null) cancel(frame); frame = null; shown = target.length; notify(); if (done) {const callback=done;done=null;callback();} }
    };
  };
})();
