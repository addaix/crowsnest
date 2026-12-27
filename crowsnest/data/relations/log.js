/* One session's log: what it told its person, newest first, with what still waits on top.

   `cnLog(kit, opts)` draws into `opts.into` and returns `{show, hide}`. It holds no
   address and no history of its own: `show(place)` draws the place it is given, and a tap
   that changes the place calls `opts.go(place, push)`, so the page decides what an entry of
   the history is. A place is `{id, name, only: [filters], oldest: bool}`.

   It loads the documents crowsnest.session_logs writes (`opts.href` + `log-….json`): the
   head, then one day at a time, the newest first. Every word in them was written by a
   session: it is set as text, through the page's own helpers (`kit`), never as markup.

   What it never says: that nothing waits on the person. The reading can miss an ask, so an
   empty list says what was read, and up to when. */
var cnLog = function (kit, opts) {
  'use strict';
  var el = kit.el, READS = 1; /* the version of the documents this can read */
  var WAIT_MS = 15000;
  var FIRST_UNSURE = 3; /* of the asks that may still wait: the rest is one tap away */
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
    ['asks', 'Waits on me', 'what waits on you'], ['answers', 'Answers', 'answers'],
    ['recap', 'Recaps', 'recaps'], ['writeback', 'Write-backs', 'write-backs']
  ];
  var place = null, head = null, days = [], failed = '', busy = false, run = 0;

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
  function open() {
    var mine = ++run;
    head = null; days = []; failed = ''; busy = true;
    draw();
    get(place.name + '.json').then(function (doc) {
      if (mine !== run) return;
      busy = false;
      if (doc && doc.v !== READS) failed = 'This page is older than the log. Reload it';
      else if (doc) head = doc;
      else failed = 'This session has no log yet. Logs hold the last days of the sessions that are open';
      draw();
      if (head) enough();
    }, function (e) { if (mine === run) { busy = false; failed = 'Could not load the log: ' + e.message; draw(); } });
  }
  function unread() { return head.days.slice(days.length); }
  function matching(day) { /* how many messages of a day the filters keep, as the head counts them */
    var kinds = place.only.filter(function (k) { return k !== 'asks'; });
    if (!kinds.length) return place.only.length ? 0 : day.messages;
    return kinds.some(function (k) { return (day.kinds || {})[k]; }) ? 1 : 0;
  }
  function enough() { /* the newest day, and with a filter on, the days down to one that has something */
    var left = unread();
    if (busy || failed || !left.length) return;
    if (!days.length || (!shown().length && left.some(matching))) more();
  }
  function more() {
    var day = unread()[0], mine = run;
    if (!day || busy) return;
    busy = true; failed = ''; tell();
    get(day.document).then(function (doc) {
      if (mine !== run) return;
      busy = false;
      days.push(doc || { day: day.day, messages: [], gone: true });
      draw(); enough();
    }, function (e) { if (mine === run) { busy = false; failed = 'Could not load ' + day.day + ': ' + e.message; draw(); } });
  }

  /* ---------- what is shown ---------- */
  function loaded() { return days.reduce(function (all, d) { return all.concat(d.messages); }, []); }
  function shown() {
    var kinds = place.only.filter(function (k) { return k !== 'asks'; });
    var all = loaded().filter(function (m) { return !place.only.length || kinds.some(function (k) { return m[k]; }); });
    return place.oldest ? all.reverse() : all;
  }
  function waiting() { return head.asks.filter(function (a) { return a.state === 'open' || a.state === 'unsure'; }); }
  function count(id) {
    if (id === 'asks') return waiting().length;
    return head.days.reduce(function (n, d) { return n + ((d.kinds || {})[id] || 0); }, 0);
  }

  /* ---------- the parts ---------- */
  function copyRow(text) {
    var b = el('button', { type: 'button', class: 'log-copy', 'aria-label': 'Copy: ' + text }, [el('code', { text: text }), el('span', { class: 'log-copied', 'aria-live': 'polite' }), icon('copy')]);
    b.addEventListener('click', function () {
      kit.copy(text).then(function (ok) {
        b.querySelector('.log-copied').textContent = ok ? 'Copied' : 'Select it to copy';
        setTimeout(function () { b.querySelector('.log-copied').textContent = ''; }, 2500);
      });
    });
    return b;
  }
  function refName(url) { var m = /github\.com\/([^/]+\/[^/]+)\/(?:issues|pull)\/(\d+)/.exec(url); return m ? m[1] + '#' + m[2] : url.replace(/^https?:\/\//, '').slice(0, 40); }
  function askCard(a) {
    var open = a.state === 'open', times = a.said_in.length;
    var card = el('article', { class: 'log-ask' + (open ? '' : ' may') }, [
      el('p', { class: 'log-kind' }, [icon('asks'), el('b', { text: open ? 'Waits on you since ' + when(a.since) : 'May still wait on you' }),
        open ? null : el('span', { text: 'Asked ' + when(a.since) + (a.typed_after ? '. You wrote after it, and I could not tell if that answered it.' : '.') })]),
      kit.prose(a.text)]);
    a.replies.concat(a.commands).forEach(function (text) { card.appendChild(copyRow(text)); });
    var links = a.refs.filter(web);
    if (links.length) card.appendChild(el('div', { class: 'log-acts' }, links.slice(0, 4).map(function (u) { return el('a', { class: 'btn', href: u, target: '_blank', rel: 'noopener noreferrer' }, [refName(u), icon('out')]); })));
    if (times > 1 || a.also.length) {
      card.appendChild(el('details', { class: 'log-more' }, [el('summary', {}, [icon('more'), times > 1 ? 'Asked ' + times + ' times, last ' + when(a.last) : 'Put another way too'])]
        .concat(a.also.map(function (t) { return kit.prose(t); }))));
    }
    return card;
  }
  function asksPart() {
    var all = waiting(), box = el('section', { class: 'log-part', 'aria-label': 'Still open' });
    var sure = all.filter(function (a) { return a.state === 'open'; }), may = all.filter(function (a) { return a.state !== 'open'; });
    if (!all.length) {
      box.appendChild(el('p', { class: 'log-none', text: 'No open ask found, read up to ' + when(head.read_to) + '. This reading can miss one.' }));
      return box;
    }
    box.appendChild(el('h2', { text: 'Still open' }));
    sure.forEach(function (a) { box.appendChild(askCard(a)); });
    may.slice(0, FIRST_UNSURE).forEach(function (a) { box.appendChild(askCard(a)); });
    if (may.length > FIRST_UNSURE) {
      var rest = el('details', { class: 'log-rest' }, [el('summary', {}, [icon('more'), (may.length - FIRST_UNSURE) + ' more that may still wait'])]);
      rest.addEventListener('toggle', function () { /* drawn when asked for: a long session has hundreds */
        if (rest.open && rest.childNodes.length === 1) may.slice(FIRST_UNSURE).forEach(function (a) { rest.appendChild(askCard(a)); });
      });
      box.appendChild(rest);
    }
    if (head.older) box.appendChild(el('p', { class: 'log-none', text: many(head.older, 'older ask') + ' may still wait too. ' + (head.older === 1 ? 'It is' : 'They are') + ' in the session.' }));
    return box;
  }
  function partOf(m, name) { return m.parts.filter(function (p) { return p.part === name; })[0]; }
  function lead(m) { /* the row's own words: its recap, else what it said first */
    var p = partOf(m, 'recap') || partOf(m, 'telling') || m.parts[0] || { text: '' };
    var para = String(p.text).split(/\n\s*\n/).filter(function (t) { return t.trim(); })[0] || '';
    return kit.plain(para);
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
    m.parts.forEach(function (p) {
      if (PART[p.part]) box.appendChild(el('p', { class: 'log-of', text: PART[p.part] + (p.about ? ': ' + p.about : '') }));
      box.appendChild(kit.prose(p.text));
    });
    return box;
  }
  function became(m) { /* what is known of the asks this message holds, when it is over */
    var found = head.asks.filter(function (a) { return m.asks.indexOf(a.id) >= 0; });
    var over = found.filter(function (a) { return a.state === 'answered' || a.state === 'settled'; });
    if (!over.length) return null;
    var a = over[0], says = a.state === 'answered' ? 'You answered at ' + when(a.settled_at) : 'Settled ' + when(a.settled_at) + ': ' + refName(a.settled_by) + ' was closed';
    return el('p', { class: 'log-note', text: over.length === found.length ? says : says + '. It asks something else too.' });
  }
  function row(m) {
    var kind = kindOf(m), marks = [];
    if (m.recap && kind[0] !== 'recap') marks.push(['recap', 'Recap']);
    if (m.answers && kind[0] !== 'answers') marks.push(['answers', 'Answers you']);
    if (m.writeback) marks.push(['writeback', 'Write-back']);
    var box = el('details', { class: 'log-row', 'data-id': m.id }, [el('summary', {}, [
      el('span', { class: 'log-side' }, [el('time', { datetime: m.at, text: time(m.at) }), icon(kind[0])]),
      el('span', { class: 'log-main' }, [
        el('span', { class: 'log-kind' }, [el('b', { text: kind[1] }), m.asked ? el('span', { text: '“' + m.asked + '”' }) : null]),
        el('span', { class: 'log-say', text: lead(m) }),
        marks.length ? el('span', { class: 'log-marks' }, marks.map(function (k) { return el('span', {}, [icon(k[0]), k[1]]); })) : null])])]);
    var over = became(m);
    if (over) box.querySelector('.log-main').appendChild(over);
    box.addEventListener('toggle', function () { if (box.open && box.childNodes.length === 1) box.appendChild(whole(m)); });
    return box;
  }
  function isQuiet(m) {
    return m.says !== 'asks' && !m.asks.length && !m.answers && !m.recap && !m.writeback && !m.kinds.length &&
      m.parts.reduce(function (n, p) { return n + p.text.length; }, 0) <= SHORT;
  }
  function rows(list, box) { /* by day, and the short updates between two others in one line */
    var day = '';
    for (var i = 0; i < list.length; i++) {
      var said = dayWord(list[i].at), end = i;
      if (said !== day) { day = said; box.appendChild(el('h3', { text: day })); }
      while (end < list.length && !place.only.length && isQuiet(list[end]) && dayWord(list[end].at) === day) end++;
      if (end - i < 2) { box.appendChild(row(list[i])); continue; }
      var some = list.slice(i, end), ends = [some[0].at, some[some.length - 1].at].sort();
      box.appendChild(el('details', { class: 'log-quiet' }, [el('summary', {}, [icon('more'), some.length + ' short updates', el('time', { text: time(ends[0]) + ' to ' + time(ends[1]) })])].concat(some.map(row))));
      i = end - 1;
    }
  }
  function sentence(list) { /* what is on the screen, in words, with the way out of a filter */
    var box = el('p', { class: 'log-says' }), all = head.days.reduce(function (n, d) { return n + d.messages; }, 0);
    if (!place.only.length) box.appendChild(document.createTextNode(many(all, 'message') + ' in the last days. Read up to ' + when(head.read_to) + '.'));
    else {
      var names = FILTERS.filter(function (f) { return on(f[0]); }).map(function (f) { return f[2]; });
      var said = names.length > 1 ? names.slice(0, -1).join(', ') + ' or ' + names[names.length - 1] : names[0];
      var kinds = place.only.filter(function (k) { return k !== 'asks'; });
      box.appendChild(document.createTextNode('Only ' + said + (kinds.length ? ': ' + many(list.length, 'message') + ' of the ' + loaded().length + ' loaded' : '') + '. '));
      box.appendChild(el('button', { type: 'button', class: 'log-link', text: 'Clear', on: { click: function () { go({ only: [] }, true); } } }));
    }
    return box;
  }
  function go(change, push) { opts.go(Object.assign({}, place, change), push); }
  function toggle(id) {
    var next = FILTERS.map(function (f) { return f[0]; }).filter(function (f) { return f === id ? !on(f) : on(f); });
    go({ only: next }, true);
  }
  function bar() {
    var s = (head && head.session) || {}, url = web(s.session_url) ? s.session_url : '';
    return el('header', { class: 'log-bar' }, [
      el('div', { class: 'log-top' }, [
        el('button', { type: 'button', class: 'log-back', on: { click: function () { opts.back(); } } }, [icon('back'), 'Back']),
        el('h1', { text: s.label || place.label || 'Log' }), s.home ? el('span', { class: 'log-home', text: s.home }) : null,
        url ? el('a', { class: 'iconbtn', href: url, target: '_blank', rel: 'noopener noreferrer', 'aria-label': 'Open the session', title: 'Open the session' }, [icon('out')]) : null]),
      head ? el('div', { class: 'log-chips', role: 'group', 'aria-label': 'Show only' }, FILTERS.map(function (f) {
        return el('button', { type: 'button', class: 'log-chip', 'data-k': f[0], 'aria-pressed': String(on(f[0])), on: { click: function () { toggle(f[0]); } } }, [f[1], el('span', { class: 'n', text: String(count(f[0])) }), on(f[0]) ? icon('x') : null]);
      }).concat([el('button', { type: 'button', class: 'log-chip log-order', on: { click: function () { go({ oldest: !place.oldest }, false); } } }, [icon('order'), place.oldest ? 'Oldest first' : 'Newest first'])])) : null]);
  }
  function foot() {
    var box = el('div', { class: 'log-foot', 'aria-live': 'polite' }), left = head ? unread() : [];
    if (failed) box.appendChild(el('p', { class: 'log-failed', text: failed + '.' }));
    if (busy) box.appendChild(el('p', { class: 'log-wait', text: 'Loading…' }));
    else if (failed) box.appendChild(el('button', { type: 'button', class: 'btn', text: 'Try again', on: { click: function () { failed = ''; if (head) more(); else open(); } } }));
    else if (left.length) box.appendChild(el('button', { type: 'button', class: 'btn', text: 'Load ' + many(left[0].messages, 'earlier message'), on: { click: more } }));
    else if (head) box.appendChild(el('p', { class: 'log-none', text: 'That is all the log holds. What came before is in the session.' }));
    return box;
  }
  function tell() { var was = opts.into.querySelector('.log-foot'); if (was) was.replaceWith(foot()); }
  function draw() {
    var into = opts.into, at = document.activeElement, key = at && into.contains(at) ? at.getAttribute('data-k') : '';
    var opened = Array.prototype.map.call(into.querySelectorAll('.log-row[open]'), function (r) { return r.getAttribute('data-id'); });
    var chips = into.querySelector('.log-chips'), across = chips ? chips.scrollLeft : 0;
    into.textContent = '';
    into.appendChild(bar());
    var body = el('div', { class: 'log-body' });
    if (head) {
      var list = shown();
      body.appendChild(sentence(list));
      if (!place.only.length || on('asks')) body.appendChild(asksPart());
      if (place.only.join() !== 'asks') {
        var part = el('section', { class: 'log-part', 'aria-label': 'What it told you' }, [el('h2', { text: 'What it told you' })]);
        rows(list, part);
        if (!list.length && !busy && !unread().length) part.appendChild(el('p', { class: 'log-none', text: 'None in what was read, up to ' + when(head.read_to) + '.' }));
        body.appendChild(part);
      }
    }
    if (!head || place.only.join() !== 'asks') body.appendChild(foot());
    into.appendChild(body);
    if (chips && into.querySelector('.log-chips')) into.querySelector('.log-chips').scrollLeft = across;
    opened.forEach(function (id) { var r = into.querySelector('.log-row[data-id="' + CSS.escape(id) + '"]'); if (r) r.open = true; });
    if (key) { var k = into.querySelector('[data-k="' + key + '"]'); if (k) k.focus({ preventScroll: true }); }
  }
  return {
    show: function (next) {
      var same = place && place.name === next.name && (head || busy);
      place = { id: next.id, name: next.name, label: next.label || '', only: (next.only || []).filter(function (k) { return FILTERS.some(function (f) { return f[0] === k; }); }), oldest: !!next.oldest };
      if (same) { draw(); if (head) enough(); } else open();
    },
    hide: function () { run++; place = null; head = null; days = []; busy = false; failed = ''; opts.into.textContent = ''; }
  };
};
