/* One session's log: what it told its person, newest first, with what still waits on top.

   `cnLog(kit, opts)` draws into `opts.into` and returns `{show, hide}`. It holds no
   address and no history of its own: `show(place)` draws the place it is given, and a tap
   that changes the place calls `opts.go(place, push)`, so the page decides what an entry of
   the history is. A place is `{id, name, only: [filters], oldest: bool}`.

   It loads the documents crowsnest.session_logs writes (`opts.href` + `log-….json`): the
   head, then one day at a time, the newest first. Every word in them was written by a
   session: it is set as text, through the page's own helpers (`kit`), never as markup.

   What it never says: that nothing waits on the person. The reading can miss an ask, so an
   empty list says what was read and up to when, no filter shows a zero for it, and an older
   ask that may still wait is always named. A log left open is looked at again each minute
   and when it is back in sight; what changed is put on the screen only where nobody is
   reading, else a button offers it. */
var cnLog = function (kit, opts) {
  'use strict';
  var el = kit.el, READS = 1; /* the version of the documents this can read */
  var WAIT_MS = 15000;
  var CHECKED = 'log-checked.json', LATE_MS = 3600000; /* when the logs were last looked at; older than this is said */
  var FIRST_OPEN = 7, FIRST_UNSURE = 3; /* of the asks that wait, and that may: the rest is one tap away */
  var PAGE = 20;
  var LOOK_MS = 60000; /* how often an open log is looked at again */
  var LEAD = 2000; /* of a paragraph, what a closed row can show of it is far less */
  var SHORT = 240; /* a message this short, that is nothing else, folds with its neighbours */
  var ICONS = {
    asks: ['M18 11V6a2 2 0 0 0-4 0', 'M14 10V4a2 2 0 0 0-4 0v2', 'M10 10.5V6a2 2 0 0 0-4 0v8', 'M18 8a2 2 0 1 1 4 0v6a8 8 0 0 1-8 8h-2c-2.8 0-4.5-.86-5.99-2.34l-3.6-3.6a2 2 0 0 1 2.83-2.82L7 15'],
    answers: ['M20 18v-2a4 4 0 0 0-4-4H4', 'm9 17-5-5 5-5'],
    recap: ['M14.5 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7.5L14.5 2z', 'M14 2v6h6', 'M16 13H8', 'M16 17H8'],
    writeback: ['M13.4 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-7.4', 'M2 6h4', 'M2 10h4', 'M2 14h4', 'M2 18h4', 'M21.4 5.6a2 2 0 0 0-3-3l-5 5-.9 3.9 3.9-.9z'],
    update: ['M12 11a1 1 0 1 0 0 2a1 1 0 0 0 0-2z', 'M5 11a1 1 0 1 0 0 2a1 1 0 0 0 0-2z', 'M19 11a1 1 0 1 0 0 2a1 1 0 0 0 0-2z'],
    back: ['m15 18-6-6 6-6'], more: ['m9 18 6-6-6-6'], out: ['M15 3h6v6', 'M10 14 21 3', 'M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6'],
    copy: ['M10 8h10a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H10a2 2 0 0 1-2-2V10a2 2 0 0 1 2-2z', 'M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2'],
    order: ['m21 16-4 4-4-4', 'M17 20V4', 'm3 8 4-4 4 4', 'M7 4v16'], x: ['M18 6 6 18', 'M6 6l12 12']
  };
  var FILTERS = [ /* id, the chip, the words of the sentence */
    ['asks', 'Waits on you', 'what waits on you'], ['answers', 'Answers', 'answers'],
    ['recap', 'Recaps', 'recaps'], ['writeback', 'Write-backs', 'write-backs']
  ];
  var ONE = { answers: 'answer', recap: 'recap', writeback: 'write-back' };
  /* `got` holds each day's document once it came (null: not found); `opened` counts the days shown. */
  var place = null, head = null, checked = null, got = {}, opened = 0, failed = '', busy = false, run = 0;
  var turn = 0, lostWhy = {}; /* `turn` drops a day asked for in the other order */
  var newer = null, looking = false, drawnOn = '', pages = {}; /* `newer`: a newer log, read and not shown yet; `pages`: how many asks each fold shows */

  function icon(name) { return kit.draw(ICONS[name]); }
  function time(iso) { var d = new Date(iso); return isNaN(d) ? '' : two(d.getHours()) + ':' + two(d.getMinutes()); }
  function two(n) { return (n < 10 ? '0' : '') + n; }
  function dayWord(iso) {
    var d = new Date(iso), now = new Date(), was = new Date(now);
    was.setDate(now.getDate() - 1);
    if (d.toDateString() === now.toDateString()) return 'Today';
    if (d.toDateString() === was.toDateString()) return 'Yesterday';
    return d.toLocaleDateString(undefined, { weekday: 'long', day: 'numeric', month: 'long' });
  }
  function when(iso) { /* a time today, else its day too */
    var d = new Date(iso);
    if (isNaN(d)) return '';
    return d.toDateString() === new Date().toDateString() ? time(iso) : d.toLocaleDateString(undefined, { day: 'numeric', month: 'short' }) + ' ' + time(iso);
  }
  function shortDay(day) { var d = new Date(day + 'T12:00:00Z'); return isNaN(d) ? 'it began' : d.toLocaleDateString(undefined, { day: 'numeric', month: 'short' }); }
  function many(n, one, more) { return n + ' ' + (n === 1 ? one : more || one + 's'); }
  function on(id) { return place.only.indexOf(id) >= 0; }
  function web(url) { return /^https?:\/\//i.test(url || ''); }

  /* ---------- loading: the head, then a day at a time ---------- */
  function get(name) {
    var stop = new AbortController(), timer = setTimeout(function () { stop.abort(); }, WAIT_MS);
    return fetch(opts.href + encodeURIComponent(name), { signal: stop.signal, cache: 'no-store', credentials: 'same-origin' }).then(function (r) {
      if (r.status === 404) return null;
      if (r.redirected || r.status === 401 || r.status === 403) throw new Error('you are signed out');
      if (!r.ok) throw new Error('the server answered ' + r.status);
      return r.json();
    }).catch(function (e) {
      if (e && e.name === 'AbortError') throw new Error('no answer in ' + WAIT_MS / 1000 + ' seconds');
      if (e instanceof SyntaxError) throw new Error('you may be signed out'); /* a sign-in page is no JSON */
      if (e instanceof TypeError) throw new Error('the server could not be reached');
      throw e;
    }).finally(function () { clearTimeout(timer); });
  }
  /* A document is made whole before it is drawn. One whose lists are missing is an error, never an empty log. */
  var BROKEN = 'its file cannot be read';
  function list(x) { return Array.isArray(x) ? x.filter(function (e) { return e !== null && e !== undefined; }) : []; }
  function text(x) { return typeof x === 'string' ? x : ''; }
  function readable(doc, needs) {
    if (doc.v !== READS) throw new Error('this page is older than the log; reload it');
    if (!needs.every(function (k) { return Array.isArray(doc[k]); })) throw new Error(BROKEN);
    return doc;
  }
  function headOf(doc) {
    readable(doc, ['asks', 'days']);
    var days = list(doc.days), oldest = days[days.length - 1] || {};
    return Object.assign({}, doc, {
      session: doc.session || {}, read_to: text(doc.read_to), since: text(doc.since) || text(oldest.day), older: Number(doc.older) || 0,
      days: days,
      asks: list(doc.asks).map(function (a) {
        return Object.assign({}, a, {
          text: text(a.text), since: text(a.since), last: text(a.last), settled_at: text(a.settled_at), settled_by: text(a.settled_by),
          said_in: list(a.said_in), also: list(a.also), replies: list(a.replies), commands: list(a.commands), refs: list(a.refs),
          state: ['open', 'answered', 'settled'].indexOf(a.state) >= 0 ? a.state : 'unsure' /* a state this page does not know closes nothing */
        });
      })
    });
  }
  function messagesOf(doc) {
    if (!doc) return doc;
    readable(doc, ['messages']);
    return Object.assign({}, doc, { messages: list(doc.messages).map(function (m) {
      return Object.assign({}, m, { at: text(m.at), asks: list(m.asks), kinds: list(m.kinds), parts: list(m.parts).map(function (p) { return Object.assign({}, p, { text: text(p.text) }); }) });
    }) });
  }
  function getDay(day) { return get(day.document).then(messagesOf); }
  function getHead() { return get(place.name + '.json').then(function (doc) { return doc && headOf(doc); }); }
  var NONE = 'No log for this session yet. Open the session to read it';
  var GONE = 'This session is no longer on this page, and its log went with it';
  function open() {
    var mine = ++run;
    head = null; checked = null; got = {}; lostWhy = {}; opened = 0; failed = ''; busy = true; turn++; newer = null; looking = false; pages = {};
    if (!place.name) { busy = false; failed = GONE; return draw(); }
    draw();
    get(CHECKED).catch(function () { return null; }).then(function (doc) { if (mine === run) { checked = doc || false; if (head) { draw(); if (apart()) look(); } } });
    getHead().then(function (doc) {
      if (mine !== run) return;
      busy = false;
      if (doc) head = doc; else failed = NONE;
      draw();
      if (!head) return;
      enough();
      if (apart()) look();
    }, function (e) { if (mine === run) { busy = false; failed = 'Could not load the log: ' + e.message; draw(); } });
  }
  function order() { return place.oldest ? head.days.slice().reverse() : head.days; }
  function unread() { return order().slice(opened); }
  function dayAt(day) { return day.day + 'T12:00:00Z'; }
  function kinds() { return place.only.filter(function (k) { return k !== 'asks'; }); }
  function matching(day) { /* whether a day has a message the filters keep, as the head counts them */
    if (!kinds().length) return !place.only.length;
    if (!day.kinds) return true; /* a head that does not count them, from an older maker: the day has to be read */
    return kinds().some(function (k) { return day.kinds[k]; });
  }
  function came(day) { return has(got, day); }
  function dayOf(day) { /* a day's document, asked for once */
    if (came(day)) return Promise.resolve(got[day.document]);
    var held = got;
    return getDay(day).then(function (doc) { held[day.document] = doc; return doc; });
  }
  function enough() { if (!busy && !failed && !opened && head.days.length) more(); }
  function more() { /* the next day; with a filter on, the days down to the next that has something */
    var day = unread()[0], mine = turn, late = !!newer;
    if (!day || busy) return;
    busy = true; failed = ''; newer = null; tell();
    dayOf(day).then(function () {
      if (mine !== turn) return;
      busy = false; opened++;
      if (!matching(day) && unread().some(matching)) return more(); /* asked now: a filter may have been pressed meanwhile */
      draw();
      if (late || unfit() || apart()) look();
    }, function (e) { if (mine === turn) { busy = false; failed = 'Could not load ' + inText(dayWord(dayAt(day))) + ': ' + e.message; draw(); } });
  }
  function again(day) { /* a day that was not found */
    var held = got;
    getDay(day).then(function (doc) { held[day.document] = doc; delete lostWhy[day.document]; }, function (e) { lostWhy[day.document] = e.message; })
      .then(function () { if (held === got) draw(); });
  }

  /* ---------- kept current ----------
     The head and the days are files of their own, sent one after the other: each day's
     `rev` stands in the head too, so a pair made in two different runs is seen. */
  function fits(day, doc) { return !!doc && (!day.rev || doc.rev === day.rev); } /* a day the head lists and that was not found does not fit either */
  function latest() { return newer || { head: head, got: got, checked: checked }; } /* what was read last, shown or only offered */
  function has(held, day) { return Object.prototype.hasOwnProperty.call(held, day.document); }
  function unfit() { var at = latest(); return at.head.days.some(function (d) { return has(at.got, d) && !fits(d, at.got[d.document]); }); }
  function apart() { /* the log shown and the check that was read are of two runs: the check says nothing of this log */
    var rev = checked && (checked.revs || {})[place.name];
    return !!(rev && head.rev && rev !== head.rev);
  }
  function changed(doc) { /* whether the last check found another log than the one read last */
    var at = latest(), rev = doc && (doc.revs || {})[place.name];
    if (!doc) return !at.checked;
    return rev && at.head.rev ? rev !== at.head.rev : !at.checked || doc.at !== at.checked.at;
  }
  function look() {
    if (!place || !place.name || document.hidden || looking || busy) return;
    var mine = run, stop = function () { if (mine === run) looking = false; };
    looking = true;
    if (!head) return void getHead().then(function (doc) { if (mine === run && doc && !busy) open(); }).then(stop, stop); /* there was none, or it could not be read: it may be there now */
    get(CHECKED).catch(function () { return null; }).then(function (doc) {
      if (mine !== run) return;
      if (changed(doc) || unfit()) return renew(mine, doc);
      if (doc) seenAt(doc); /* only now: "checked" is never said of a log that is not the one shown */
      if (newer && resting()) { take(); draw(); } else refresh(); /* nobody reads any more: what was offered takes its place */
    }).then(stop, stop);
  }
  function seenAt(doc) { if (newer) newer.checked = doc; else checked = doc; }
  function renew(mine, seen) { /* reads the newer log, with the days that are open; a failure leaves what is shown, and its time */
    var at = turn, had = opened, last = order()[opened - 1];
    return getHead().then(function (doc) {
      if (mine !== run || !doc) return;
      var days = place.oldest ? doc.days.slice().reverse() : doc.days, upto = Math.min(Math.max(had, 1), days.length), held = {}, read = latest();
      days.forEach(function (d, i) { if (last && d.document === last.document) upto = i + 1; });
      doc.days.forEach(function (d) { [got, read.got].forEach(function (from) { if (fits(d, from[d.document])) held[d.document] = from[d.document]; }); });
      var needs = days.slice(0, upto).filter(function (d) { return !held[d.document]; });
      return Promise.all(needs.map(getDay)).then(function (docs) {
        if (mine !== run || at !== turn || had !== opened || busy) return; /* moved on meanwhile: the next look reads it again */
        needs.forEach(function (d, i) { held[d.document] = docs[i]; });
        var same = (doc.rev ? doc.rev === read.head.rev : JSON.stringify(doc) === JSON.stringify(read.head)) && needs.every(function (d, i) { return has(read.got, d) && (read.got[d.document] || {}).rev === (docs[i] || {}).rev; });
        if (same) { if (seen) seenAt(seen); return refresh(); }
        newer = { head: doc, got: held, opened: upto, checked: seen || checked };
        if (resting()) { take(); draw(); } else offer();
      });
    });
  }
  function resting() { /* at the top, nothing opened, nothing selected: a new log can take the place of the old one */
    return window.scrollY < 8 && !opts.into.querySelector('details[open]') && String(window.getSelection()) === '';
  }
  function take() { head = newer.head; got = newer.got; opened = newer.opened; checked = newer.checked; newer = null; lostWhy = {}; failed = ''; turn++; }
  function offer() {
    var bar = opts.into.querySelector('.log-bar'), was = bar && bar.querySelector('.log-new');
    if (!bar || was) return;
    bar.appendChild(el('div', { class: 'log-new', role: 'status' }, [el('button', { type: 'button', class: 'btn', text: 'The log has changed. Show it', on: { click: function () { if (newer) take(); draw(); window.scrollTo(0, 0); } } })]));
  }
  function refresh() { /* the line that says how old the log is, and the words for the days once it is another day */
    if (!head || !place) return;
    if (drawnOn !== new Date().toDateString()) return draw();
    var was = opts.into.querySelector('.log-fresh');
    if (was) was.replaceWith(freshness());
  }
  setInterval(function () { refresh(); look(); }, LOOK_MS);
  document.addEventListener('visibilitychange', function () { if (!document.hidden) { refresh(); look(); } });

  /* ---------- what is shown ---------- */
  function shown() { /* the messages of the days opened, in order; a day not found stands as itself */
    return order().slice(0, opened).reduce(function (all, day) {
      var doc = got[day.document];
      if (!came(day)) return all;
      if (!doc) return matching(day) ? all.concat([{ gone: day, at: dayAt(day) }]) : all;
      var some = doc.messages.filter(function (m) { return !place.only.length || kinds().some(function (k) { return m[k]; }); });
      return all.concat(place.oldest ? some.slice().reverse() : some);
    }, []);
  }
  function canDo(a) { return !a.typed_after && (a.replies.length || a.commands.length || a.refs.length) ? 1 : 0; }
  function waiting(state) { /* the last asked first; of those that may wait, first the ones that name what to do and that nothing typed since may have answered */
    return head.asks.filter(function (a) { return a.state === state; }).sort(function (a, b) { return (state === 'unsure' && canDo(b) - canDo(a)) || (a.last < b.last ? 1 : a.last > b.last ? -1 : 0); });
  }
  function mayWait() { return waiting('unsure').length + (head.older || 0); }
  function count(id) {
    if (id === 'asks') return (waiting('open').length || '') + (mayWait() ? '+' : ''); /* never a zero: the reading can miss one */
    if (!head.days.every(function (d) { return d.kinds; })) return ''; /* not counted: no zero is claimed */
    return head.days.reduce(function (n, d) { return n + (d.kinds[id] || 0); }, 0);
  }

  /* ---------- the parts ---------- */
  function inText(day) { return day === 'Today' || day === 'Yesterday' ? day.toLowerCase() : day; }
  function sessionUrl() { var s = (head && head.session) || {}; return web(s.session_url) ? s.session_url : web(place.url) ? place.url : ''; }
  function openSession(cls) { var url = sessionUrl(); return url ? el('a', { class: cls || 'btn', href: url, target: '_blank', rel: 'noopener noreferrer' }, ['Open session', icon('out')]) : null; }
  function fold(key, cls, says, fill) { /* what is in it is drawn when it is opened, and it stays open when the page is drawn again */
    var box = el('details', { class: cls, 'data-fold': key }, [el('summary', {}, [icon('more')].concat(says))]);
    box.addEventListener('toggle', function () { if (box.open && box.childNodes.length === 1) fill(box); });
    return box;
  }
  function copyRow(text, says) {
    var b = el('button', { type: 'button', class: 'log-copy', 'aria-label': says + ', copy: ' + text }, [el('span', { class: 'log-to' }, [el('span', { text: says }), el('code', { text: text })]), el('span', { class: 'log-copied', 'aria-live': 'polite' }), icon('copy')]);
    b.addEventListener('click', function () {
      kit.copy(text).then(function (ok) {
        b.querySelector('.log-copied').textContent = ok ? 'Copied' : 'Select it to copy';
        setTimeout(function () { b.querySelector('.log-copied').textContent = ''; }, 2500);
      });
    });
    return b;
  }
  function refName(url) { var m = /github\.com\/([^/]+\/[^/]+)\/(?:issues|pull)\/(\d+)/.exec(url); return m ? m[1] + '#' + m[2] : url.replace(/^https?:\/\//, '').slice(0, 40); }
  function itsMessage(a, box) { /* the message that asked last, whole, read where the ask is */
    var day = head.days.filter(function (d) { return d.day === String(a.last).slice(0, 10); })[0];
    if (a.also.length) { /* every wording joined to this ask: were one another ask, it is seen here */
      box.appendChild(el('p', { class: 'log-of', text: 'Also asked as' }));
      a.also.forEach(function (t) { box.appendChild(kit.prose(t)); });
      box.appendChild(el('p', { class: 'log-of', text: 'The whole message' }));
    }
    var line = el('p', { class: 'log-none', text: day ? 'Loading…' : 'It is older than this log. Open the session to read it.' });
    box.appendChild(line);
    if (day) dayOf(day).then(function (doc) {
      var m = doc && doc.messages.filter(function (m) { return a.said_in.indexOf(m.id) >= 0; })[0];
      if (m) line.replaceWith(whole(m)); else line.textContent = 'It could not be found. Open the session to read it.';
    }, function (e) {
      line.textContent = 'Could not load it: ' + e.message + '. Close this and open it to try again.';
      box.addEventListener('toggle', function () { while (box.childNodes.length > 1) box.lastChild.remove(); }, { once: true });
    });
  }
  function askCard(a) {
    var open = a.state === 'open', times = a.said_in.length;
    var links = a.refs.filter(web).slice(0, 4).map(function (u) { return el('a', { class: 'btn', href: u, target: '_blank', rel: 'noopener noreferrer' }, [refName(u), icon('out')]); });
    return el('article', { class: 'log-ask' + (open ? '' : ' may') }, [
      el('p', { class: 'log-kind' }, [icon('asks'), el('b', { text: open ? 'Waits on you since ' + when(a.since) : 'May still wait on you' }),
        open ? null : el('span', { text: 'Asked ' + when(a.since) + '.' + (a.typed_after ? ' You wrote since; it may be answered.' : '') })]),
      kit.prose(a.text)]
      .concat(a.replies.map(function (t) { return copyRow(t, 'Reply with'); }), a.commands.map(function (t) { return copyRow(t, 'Run this'); }),
        [links.length ? el('div', { class: 'log-acts' }, links) : null, el('div', { class: 'log-under' }, [
          fold('ask:' + a.id, 'log-more', [times > 1 ? 'Asked ' + times + ' times, last ' + when(a.last) : 'The whole message'], function (box) { itsMessage(a, box); }), openSession('log-go')])]));
  }
  function asksPart() {
    var box = el('section', { class: 'log-part', 'aria-label': 'Waits on you' });
    var sure = waiting('open'), may = waiting('unsure'), all = sure.concat(may);
    if (!all.length && !head.older) {
      box.appendChild(el('p', { class: 'log-none', text: 'No open ask found, read up to ' + when(head.read_to) + '. This reading can miss one.' }));
      return box;
    }
    box.appendChild(el('h2', { text: sure.length ? 'Waits on you' : 'May still wait on you' }));
    some(sure, FIRST_OPEN, 'open', ' more that ' + (sure.length === FIRST_OPEN + 1 ? 'waits' : 'wait') + ' on you');
    some(may, FIRST_UNSURE, 'may', ' more that may still wait');
    function some(asks, first, key, says) { /* the first are cards; the rest is drawn when it is opened, a page of it at a time */
      asks.slice(0, first).forEach(function (a) { box.appendChild(askCard(a)); });
      if (asks.length > first) box.appendChild(fold('rest:' + key, 'log-rest', [(asks.length - first) + says], function (rest) { page(rest, asks.slice(first), key, pages[key] || PAGE); }));
    }
    function page(rest, asks, key, upto) { /* `pages` keeps how far it was read, for when the log is drawn again */
      asks.slice(0, upto).forEach(function (a) { rest.appendChild(askCard(a)); });
      var left = asks.length - upto;
      if (left > 0) rest.appendChild(el('button', { type: 'button', class: 'btn', text: 'Show ' + Math.min(PAGE, left) + ' more of ' + left, on: { click: function () { this.remove(); pages[key] = (pages[key] || PAGE) + PAGE; page(rest, asks.slice(upto), key, PAGE); } } }));
    }
    if (head.older) {
      box.appendChild(el('p', { class: 'log-older', text: (all.length ? '' : 'No recent ask found. ') + many(head.older, 'older ask') + ' may still wait' + (all.length ? ' too' : '') + ', from before ' + shortDay(head.since) + '. Open the session to read ' + (head.older === 1 ? 'it.' : 'them.') }));
      if (!all.length && sessionUrl()) box.appendChild(el('div', { class: 'log-acts' }, [openSession()]));
    }
    return box;
  }
  function partOf(m, name) { return m.parts.filter(function (p) { return p.part === name; })[0]; }
  function lead(m) { /* the row's own words: its recap, else what it said first */
    var p = partOf(m, 'recap') || partOf(m, 'telling') || m.parts[0] || { text: '' };
    var para = String(p.text).split(/\n\s*\n/).filter(function (t) { return t.trim(); })[0] || '';
    return kit.plain(para.slice(0, LEAD));
  }
  function kindOf(m) {
    if (m.says === 'asks') return ['asks', 'Asks you'];
    if (m.answers) return ['answers', 'Answers you'];
    if (m.recap) return ['recap', 'Recap'];
    return ['update', 'Update'];
  }
  var PART = { recap: 'Its recap', writeback: 'Its write-back', telling: 'It tells of another session' };
  function whole(m) {
    var box = el('div', { class: 'log-whole' });
    var recap = partOf(m, 'recap'); /* first: it is what the closed row showed */
    (recap ? [recap] : []).concat(m.parts.filter(function (p) { return p !== recap; })).forEach(function (p) {
      if (PART[p.part]) box.appendChild(el('p', { class: 'log-of', text: PART[p.part] + (p.about ? ': ' + p.about : '') }));
      box.appendChild(kit.prose(p.text));
    });
    return box;
  }
  function stands(m) { /* how the asks this message holds stand now: what is still open comes first */
    /* An ask the head does not know, or that was made again after it was answered, is in a newer log than the head: it may wait. */
    var found = m.asks.map(function (id) {
      var a = head.asks.filter(function (a) { return a.id === id; })[0];
      return !a || (a.settled_at && a.settled_at < m.at) ? { state: 'unsure' } : a;
    });
    var is = function (state) { return found.filter(function (a) { return a.state === state; }); };
    var over = is('answered').concat(is('settled')), a = over[0], open = is('open').length;
    var closed = !a ? '' : a.state === 'answered' ? 'You answered at ' + when(a.settled_at) + '.' : 'Settled ' + when(a.settled_at) + ': ' + refName(a.settled_by) + ' was closed.';
    if (!found.length) return null;
    if (over.length === found.length) return { note: closed };
    return { open: !!open, says: (closed ? 'Part of it ' + (open ? 'still waits' : 'may still wait') : open ? 'Still waits' : 'May still wait') + ' on you', note: closed && 'Another part: ' + closed.charAt(0).toLowerCase() + closed.slice(1) };
  }
  function row(m) {
    var kind = kindOf(m), marks = [], now = stands(m);
    if (now && now.says) kind = ['asks', now.says];
    if (m.recap && kind[0] !== 'recap') marks.push(['recap', 'Recap']);
    if (m.answers && kind[0] !== 'answers') marks.push(['answers', 'Answers you']);
    if (m.writeback) marks.push(['writeback', 'Write-back']);
    var box = el('details', { class: 'log-row' + (now && now.open ? ' waits' : ''), 'data-fold': 'row:' + m.id }, [el('summary', {}, [
      el('span', { class: 'log-side' }, [el('time', { datetime: m.at, text: time(m.at) }), icon(kind[0])]),
      el('span', { class: 'log-main' }, [
        el('span', { class: 'log-kind' }, [el('b', { text: kind[1] }), m.asked ? el('span', { text: '“' + m.asked + '”' }) : null]),
        el('span', { class: 'log-say', text: lead(m) }),
        marks.length ? el('span', { class: 'log-marks' }, marks.map(function (k) { return el('span', {}, [icon(k[0]), k[1]]); })) : null])])]);
    if (now && now.note) box.querySelector('.log-main').appendChild(el('span', { class: 'log-note', text: now.note }));
    box.addEventListener('toggle', function () { if (box.open && box.childNodes.length === 1) box.appendChild(whole(m)); });
    return box;
  }
  function isQuiet(m) {
    return !m.gone && m.says !== 'asks' && !m.asks.length && !m.answers && !m.recap && !m.writeback && !m.kinds.length &&
      m.parts.reduce(function (n, p) { return n + p.text.length; }, 0) <= SHORT;
  }
  function rows(list, box) { /* by day, and the short updates between two others in one line */
    var day = '';
    function lost(d) {
      return el('div', { class: 'log-lost' }, [el('p', { class: 'log-none', text: 'This day could not be found (' + many(d.messages, 'message') + ').' + (lostWhy[d.document] ? ' Tried again: ' + lostWhy[d.document] + '.' : '') }), el('button', { type: 'button', class: 'btn', text: 'Try again', on: { click: function () { again(d); } } })]);
    }
    for (var i = 0; i < list.length; i++) {
      var said = dayWord(list[i].at), end = i;
      if (said !== day) { day = said; box.appendChild(el('h3', { text: day })); }
      if (list[i].gone) { box.appendChild(lost(list[i].gone)); continue; }
      while (end < list.length && !place.only.length && isQuiet(list[end]) && dayWord(list[end].at) === day) end++;
      if (end - i < 2) { box.appendChild(row(list[i])); continue; }
      var some = list.slice(i, end), ends = [some[0].at, some[some.length - 1].at].sort();
      box.appendChild(quiet(some, ends));
      i = end - 1;
    }
  }
  function quiet(some, ends) {
    return fold('quiet:' + ends[0], 'log-quiet', [some.length + ' short updates', el('time', { text: time(ends[0]) + ' to ' + time(ends[1]) })], function (box) { some.map(row).forEach(function (r) { box.appendChild(r); }); });
  }
  function freshness() { /* when the last message came, and when the log was last looked at: a stopped maker is no quiet session */
    var box = el('p', { class: 'log-says log-fresh' }, ['Last message ' + when(head.read_to) + '.']);
    if (checked === null) return box; /* on its way */
    if (!checked || isNaN(new Date(checked.at))) { box.appendChild(document.createTextNode(' When it was last checked is not known.')); return box; }
    var ago = Date.now() - new Date(checked.at), hours = Math.round(ago / 3600000);
    if (list(checked.behind).indexOf(place.name) >= 0) box.appendChild(el('b', { text: ' This log is behind: the check at ' + when(checked.at) + ' did not get to it.' }));
    else if (ago > LATE_MS) box.appendChild(el('b', { text: ' Last checked ' + when(checked.at) + ', ' + many(hours, 'hour') + ' ago: newer messages may be missing.' }));
    else if (!apart()) box.appendChild(document.createTextNode(' Checked ' + when(checked.at) + '.'));
    return box;
  }
  function waits() { /* the first question, first */
    var sure = waiting('open').length, may = mayWait();
    if (sure) return many(sure, 'thing waits', 'things wait') + ' on you' + (may ? ', others may. ' : '. ');
    return may ? many(may, 'thing') + ' may still wait on you. ' : '';
  }
  function sentence(list) { /* what is on the screen, in words, with the way out of a filter */
    var box = el('p', { class: 'log-says' }), some = list.filter(function (m) { return !m.gone; }).length, all = head.days.reduce(function (n, d) { return n + d.messages; }, 0);
    if (!place.only.length) {
      if (waits()) box.appendChild(el('b', { text: waits() }));
      box.appendChild(document.createTextNode(many(all, 'message') + ' since ' + shortDay(head.since) + '.'));
    }
    else {
      var names = FILTERS.filter(function (f) { return on(f[0]); }).map(function (f) { return f[2]; });
      var said = names.length > 1 ? names.slice(0, -1).join(', ') + ' or ' + names[names.length - 1] : names[0];
      var of = kinds().length === 1 && count(kinds()[0]) !== '' ? some + ' of ' + many(count(kinds()[0]), ONE[kinds()[0]]) + ' shown' : many(some, 'message') + ' shown';
      box.appendChild(document.createTextNode('Only ' + said + (kinds().length ? ': ' + of : '') + '. '));
      box.appendChild(el('button', { type: 'button', class: 'log-link', text: 'Clear', on: { click: function () { go({ only: [] }, true); } } }));
    }
    return box;
  }
  function go(change, push) { opts.go(Object.assign({}, place, change), push); if (push) window.scrollTo(0, 0); } /* a filter is another list: from its top, with the words that say what it shows */
  function toggle(id) {
    var next = FILTERS.map(function (f) { return f[0]; }).filter(function (f) { return f === id ? !on(f) : on(f); });
    go({ only: next }, true);
  }
  function bar() {
    var s = (head && head.session) || {}, url = sessionUrl();
    return el('header', { class: 'log-bar' }, [
      el('div', { class: 'log-top' }, [
        el('button', { type: 'button', class: 'log-back', on: { click: function () { opts.back(); } } }, [icon('back'), 'Back']),
        el('h1', { text: s.label || place.label || 'Log' }), s.home ? el('span', { class: 'log-home', text: s.home }) : null,
        url ? el('a', { class: 'iconbtn', href: url, target: '_blank', rel: 'noopener noreferrer', 'aria-label': 'Open the session', title: 'Open the session' }, [icon('out')]) : null]),
      head ? el('div', { class: 'log-chips', role: 'group', 'aria-label': 'Show only' }, FILTERS.map(function (f) {
        return el('button', { type: 'button', class: 'log-chip', 'data-k': f[0], 'aria-pressed': String(on(f[0])), on: { click: function () { toggle(f[0]); } } }, [f[1], count(f[0]) === '' ? null : el('span', { class: 'n', text: String(count(f[0])) }),  on(f[0]) ? icon('x') : null]);
      }).concat([el('button', { type: 'button', class: 'log-chip log-order', on: { click: function () { go({ oldest: !place.oldest }, false); } } }, [icon('order'), place.oldest ? 'Oldest first' : 'Newest first'])])) : null]);
  }
  function foot() {
    var box = el('div', { class: 'log-foot', 'aria-live': 'polite' }), left = head ? unread().filter(matching) : [];
    if (failed === GONE) return box.appendChild(el('p', { class: 'log-says', text: GONE + '.' })), box;
    if (failed === NONE) return box.appendChild(el('p', { class: 'log-says', text: NONE + '.' })), box.appendChild(el('div', { class: 'log-acts' }, [openSession(), el('button', { type: 'button', class: 'btn', text: 'Try again', on: { click: open } })])), box;
    if (failed) box.appendChild(el('p', { class: 'log-failed', text: failed + '.' }));
    if (busy) box.appendChild(el('p', { class: 'log-wait', text: 'Loading…' }));
    else if (failed) box.appendChild(el('button', { type: 'button', class: 'btn', text: 'Try again', on: { click: function () { failed = ''; if (head) more(); else open(); } } }));
    else if (left.length) {
      var way = place.oldest ? 'later' : 'earlier', one = kinds().length === 1 && ONE[kinds()[0]];
      box.appendChild(el('button', { type: 'button', class: 'btn', text: 'Load ' + (place.only.length ? way + ' ' + (one ? one + 's' : 'ones') : many(left[0].messages, way + ' message')), on: { click: more } }));
    } else if (head && !place.only.length) box.appendChild(el('p', { class: 'log-none', text: 'That is all the log holds. What came before is in the session.' }));
    return box;
  }
  function tell() { var was = opts.into.querySelector('.log-foot'); if (was) was.replaceWith(foot()); }
  function unfold(keys) { /* in the order of the page, so a fold is filled before what is in it is looked for */
    keys.forEach(function (key) {
      var box = opts.into.querySelector('[data-fold="' + CSS.escape(key) + '"]');
      if (!box || box.open) return;
      box.open = true;
      box.dispatchEvent(new Event('toggle')); /* the browser's own comes too late for the next key */
    });
  }
  function draw() { /* a log that cannot be drawn says so: half of one would look like all of it */
    try { paint(); } catch (e) {
      opts.into.textContent = '';
      opts.into.appendChild(el('div', { class: 'log-body' }, [
        el('button', { type: 'button', class: 'log-back', on: { click: function () { opts.back(); } } }, [icon('back'), 'Back']),
        el('p', { class: 'log-failed', text: 'Could not show this log: ' + BROKEN + '.' }), el('div', { class: 'log-acts' }, [openSession()])]));
    }
  }
  function paint() {
    var into = opts.into, y = window.scrollY, at = document.activeElement, key = at && into.contains(at) ? at.getAttribute('data-k') : '';
    var unfolded = Array.prototype.map.call(into.querySelectorAll('details[open][data-fold]'), function (r) { return r.getAttribute('data-fold'); });
    var chips = into.querySelector('.log-chips'), across = chips ? chips.scrollLeft : 0;
    into.textContent = '';
    drawnOn = new Date().toDateString();
    into.appendChild(bar());
    if (newer) offer();
    var body = el('div', { class: 'log-body' });
    if (head) {
      var list = shown();
      body.appendChild(sentence(list));
      body.appendChild(freshness());
      if (!place.only.length || on('asks')) body.appendChild(asksPart());
      if (place.only.join() !== 'asks') {
        var part = el('section', { class: 'log-part', 'aria-label': 'What it told you' }, [el('h2', { text: 'What it told you' })]);
        rows(list, part);
        if (!list.length && !busy && !failed && !unread().some(matching)) part.appendChild(el('p', { class: 'log-none', text: 'None found since ' + shortDay(head.since) + '. This reading can miss one.' }));
        body.appendChild(part);
      }
    }
    if (!head || place.only.join() !== 'asks') body.appendChild(foot());
    into.appendChild(body);
    unfold(unfolded); /* before anything that measures: a page with its folds closed is shorter, and would be scrolled up */
    if (chips && into.querySelector('.log-chips')) into.querySelector('.log-chips').scrollLeft = across;
    if (window.scrollY !== y) window.scrollTo(0, y);
    if (key) { var k = into.querySelector('[data-k="' + key + '"]'); if (k) k.focus({ preventScroll: true }); }
  }
  return {
    show: function (next) {
      var same = place && place.name === next.name && (head || busy), turned = same && place.oldest !== !!next.oldest, was = same && place.only.join();
      place = { id: next.id, name: next.name, label: next.label || '', url: next.url || '', only: (next.only || []).filter(function (k) { return FILTERS.some(function (f) { return f[0] === k; }); }), oldest: !!next.oldest };
      if (!same) return open();
      if (newer && (turned || was !== place.only.join())) take(); /* the person asked for another view; a drawing for any other reason moves nothing */
      if (turned && head) { turn++; busy = false; opened = 0; failed = ''; } /* from the other end */
      draw();
      if (!head) return;
      if (!opened) enough(); else if (!busy && !failed && !shown().length && unread().some(matching)) more();
    },
    hide: function () { run++; turn++; place = null; newer = null; looking = false; head = null; checked = null; got = {}; opened = 0; busy = false; failed = ''; opts.into.textContent = ''; }
  };
};
