/* The relations page: three lenses (inbox, map, board) over one nodes-and-links
   document. Everything they show comes from that document, already sanitised where it was
   made; this script only ever sets textContent, never markup. A page made with a console
   store also has Approvals: the one place that reads anything while the page is open (the
   store's intents, same origin), and the one place a tap writes. A page made with the
   owner's phone board also has the Pile, read and written the same way through that board's
   store (same origin too). */
(function () {
  'use strict';
  var DOC = JSON.parse(document.getElementById('relations-data').textContent);
  var CFG = JSON.parse(document.getElementById('relations-config').textContent);
  var $ = function (id) { return document.getElementById(id); };
  var EXTERNAL = '<svg class="i" viewBox="0 0 24 24" aria-hidden="true"><path d="M15 3h6v6"/><path d="M10 14 21 3"/><path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/></svg>';
  var CROSS = '<svg class="i" viewBox="0 0 24 24" aria-hidden="true"><path d="M18 6 6 18M6 6l12 12"/></svg>';
  var CHEVRON = '<svg class="i" viewBox="0 0 24 24" aria-hidden="true"><path d="m9 18 6-6-6-6"/></svg>';
  function el(tag, attrs, kids) {
    var e = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) {
      if (k === 'text') e.textContent = attrs[k];
      else if (k === 'on') Object.keys(attrs.on).forEach(function (ev) { e.addEventListener(ev, attrs.on[ev]); });
      else if (attrs[k] !== null && attrs[k] !== undefined && attrs[k] !== false) e.setAttribute(k, attrs[k]);
    });
    (kids || []).forEach(function (kid) { if (kid) e.appendChild(typeof kid === 'string' ? document.createTextNode(kid) : kid); });
    return e;
  }

  /* ---------- the document, indexed ---------- */
  var N = new Map(DOC.nodes.map(function (n) { return [n.id, n]; }));
  var OUT = {}, IN = {};
  DOC.links.forEach(function (l) {
    ((OUT[l.type] = OUT[l.type] || {})[l.source] = (OUT[l.type] || {})[l.source] || []).push(l);
    ((IN[l.type] = IN[l.type] || {})[l.target] = (IN[l.type] || {})[l.target] || []).push(l);
  });
  function outs(type, id) { return ((OUT[type] || {})[id] || []); }
  function ins(type, id) { return ((IN[type] || {})[id] || []); }
  var LINK_TYPES = DOC.graph.types.link;
  var DERIVED = Object.keys(LINK_TYPES).filter(function (t) { return LINK_TYPES[t].how === 'derived' && t !== 'works_on' && t !== 'refers_to_repo'; });
  var SESSIONS = DOC.nodes.filter(function (n) { return n.type === 'session'; });
  var OWNER = 'owner:me';
  var CLASSES = ['needs', 'working', 'closable', 'quiet', 'gone'];
  var CLASS_WORDS = { needs: 'need you', working: 'working', closable: 'can be closed', quiet: 'quiet', gone: 'exited' };
  var WHY_WORDS = { decision: 'Decisions', action: 'Errands', question: 'Questions', '': 'Waiting' };
  function cls(n) {
    var d = n.data;
    if (d.status === 'exited') return 'gone';
    if (d.group === 'assistant') return 'quiet'; /* the model behind an application: at its prompt it waits on that application, never on its person */
    if (d.group === 'needs_you' || d.status === 'waiting') return 'needs';
    if (d.group === 'working' || d.status === 'busy' || d.status === 'shell') return 'working';
    if (d.group === 'safe_to_close') return 'closable';
    return 'quiet';
  }
  var PLACE = new Map();
  function placeOf(id) {
    if (PLACE.has(id)) return PLACE.get(id).at;
    var found = { at: '', how: 'recorded' }, repo = outs('works_on', id)[0];
    if (repo) found.at = repo.target;
    else {
      var about = outs('refers_to_repo', id).slice().sort(function (a, b) { return (b.data.paths || 1) - (a.data.paths || 1); })[0];
      var folder = outs('works_in', id)[0];
      if (about) found = { at: about.target, how: 'inferred' };
      else if (folder) found.at = folder.target;
    }
    PLACE.set(id, found);
    return found.at;
  }
  function placeHow(id) { placeOf(id); return PLACE.get(id).how; }
  function label(id) { var n = N.get(id); return n ? (n.data.label || id) : id; }
  function byInterest(a, b) { return (b.data.interest - a.data.interest) || (a.data.label < b.data.label ? -1 : 1); }
  var BY_CLASS = {};
  CLASSES.forEach(function (c) { BY_CLASS[c] = []; });
  SESSIONS.forEach(function (n) { BY_CLASS[cls(n)].push(n); });
  CLASSES.forEach(function (c) { BY_CLASS[c].sort(byInterest); });

  /* ---------- state, kept in the address so a reload or a link reopens the same view ---------- */
  var SHOW = { key: 0.7, more: 0.5, all: 0 };
  var VIEWS = [
    ['all', 'Overview', 'Every live session, boxed by what it works on. Amber needs you, teal is working.'],
    ['places', 'Places', 'Which sessions share a repository or folder: one box per place.'],
    ['family', 'Family', 'Who started whom: each dispatcher and the sessions it spawned.'],
    ['talk', 'Talk', 'Who messaged whom, and what you asked of a session.'],
    ['free', 'Free', 'Everything shown, pulled together by its links: what clusters around what.']
  ];
  var OPENS_ON = CFG.entry === 'map' || CFG.entry === 'board' ? CFG.entry : 'inbox'; /* the lens an address that names none means; docket and hybrid are former names of the inbox */
  var S = { lens: OPENS_ON, box: 'all', view: 'all', show: 'key', focus: '', sel: '', explore: '', only: '', on: [], refs: false, approval: '', log: '', kinds: '', oldest: '', find: null }; /* find: what is typed in the search box; null when it is closed */
  var MAPS_OWN = ['view', 'show', 'focus', 'explore', 'only', 'on', 'refs']; /* what only the sessions' map has: an address that names one of these and no lens means the map */
  var WORD = CFG.approvals || null; /* the one word for the place where a message waits for a yes */
  var APPROVALS_ON = !!(CFG.console && WORD && typeof cnHttpStore !== 'undefined'); /* the store's script declares it; without one the page has no such place */
  var ANSWERS = CFG.answers || null; /* null: the page was made without the person's questions */
  var MACHINES = CFG.machines || []; /* the other machines whose inboxes are on this page; with none it says nothing of machines */
  function onMachine(name) { return MACHINES.length && name ? el('span', { class: 'row-machine', text: 'on ' + name }) : null; }
  var expanded = new Set();
  function readHash() {
    /* A link to the approvals as it has always been written: #approvals, or #approvals/<id> for one of them. */
    if (location.hash === '#pile' || /(^#|&)lens=pile(&|$)/.test(location.hash)) { if (PILE_ON) { location.hash = ''; toPile(''); } return; } /* the Pile is an app of its own now: a link made before goes there */
    var old = /^#approvals(?:\/(.*))?$/.exec(location.hash);
    if (old) {
      if (!APPROVALS_ON) return; /* a page made without its store has no such place: it opens as usual */
      S.lens = 'approvals';
      try { S.approval = decodeURIComponent(old[1] || ''); } catch (e) { S.approval = ''; }
      writeHash();
      return;
    }
    var given = new URLSearchParams(location.hash.slice(1));
    given.forEach(function (v, k) {
      if (k === 'on') S.on = v ? v.split(',') : [];
      else if (k === 'refs') S.refs = v === '1';
      else if (k === 'kept') S.only = v; /* the filter that waits for the map */
      else if (Object.prototype.hasOwnProperty.call(S, k)) S[k] = v;
    });
    var said = false;
    if (S.lens === 'docket') { S.lens = 'inbox'; said = true; } /* its former name, in links made before */
    if (S.lens === 'log' && !(CFG.logs && S.log)) { S.lens = OPENS_ON; given.delete('lens'); said = true; } /* a page without logs; a session gone since the link was made is said there */
    if (S.lens !== 'log') S.log = S.kinds = S.oldest = '';
    if (['map', 'inbox', 'board', 'approvals', 'log'].indexOf(S.lens) < 0) { S.lens = OPENS_ON; given.delete('lens'); said = true; } /* no place of any page: as if none was named */
    var unsaid = !given.has('lens'); /* no place, or one this page does not have (#614) */
    if (unsaid && S.lens === 'inbox' && MAPS_OWN.some(function (k) { return given.has(k); })) { S.lens = 'map'; said = true; } /* a link made when the page opened on the map did not have to say so */
    if (S.lens === 'approvals' && !APPROVALS_ON) { S.lens = OPENS_ON; unsaid = true; said = true; }
    if (S.sel && S.sel.indexOf('bundle:') !== 0 && !N.has(S.sel)) { S.sel = ''; said = true; } /* a session gone since the link was made */
    if (S.view === 'needs') { /* the map's former Needs-you view: Inbox › Asks lists the same sessions (#332) */
      S.view = 'all';
      if (unsaid || S.lens === 'map') { /* a view is the map's, whatever the page opens on */
        if (S.sel || S.explore) S.lens = 'map';
        else { S.lens = 'inbox'; S.box = ANSWERS ? 'asks' : 'all'; }
      }
      said = true;
    }
    if (S.lens !== 'approvals') S.approval = '';
    var lane = ['all', 'asks', 'answers'].indexOf(S.box) >= 0;
    if (lane ? (!ANSWERS && S.box !== 'all') : !(LCFG && LOGIC && S.box.length <= 82 && !/\s/.test(S.box))) S.box = 'all'; /* a label's name is a box too; one nothing holds falls back when the inbox is drawn */
    if (!BUILD[S.view]) S.view = 'all';
    if (!SHOW.hasOwnProperty(S.show)) S.show = 'key';
    if (S.only && (parts().indexOf(S.only) < 0 || parts().length < 2)) { S.only = ''; said = true; } /* none is in that state now, or all are */
    if (S.explore && (S.lens !== 'map' || WIDE.matches)) { S.explore = ''; said = true; } /* exploring is the narrow map's alone (#614) */
    if (given.has(inSessions() ? 'kept' : 'only')) said = true; /* the other place's word for the filter */
    if (said) writeHash(); /* the address says where the page is, not where the old link pointed */
  }
  function writeHash(push) { /* `true`: a place, 'pane': something over this one, that Back closes */
    var p = new URLSearchParams();
    ['lens', 'view', 'show', 'focus', 'sel', 'explore'].forEach(function (k) { if (S[k]) p.set(k, S[k]); });
    if (S.only) p.set(inSessions() ? 'only' : 'kept', S.only); /* elsewhere it waits for the map: said too, or a reload loses it (#789) */
    if (S.on.length) p.set('on', S.on.join(','));
    if (S.refs) p.set('refs', '1');
    if (S.lens === 'inbox' && S.box !== 'all') p.set('box', S.box);
    if (S.lens === 'approvals' && S.approval) p.set('approval', S.approval);
    if (S.lens === 'log') ['log', 'kinds', 'oldest'].forEach(function (k) { if (S[k]) p.set(k, S[k]); });
    if (S.find !== null) p.set('find', S.find);
    var url = '#' + p.toString();
    if (url === location.hash) return false;
    try { if (push) history.pushState({ at: depth() + 1, pane: push === 'pane', had: S.only }, '', url); else history.replaceState(history.state, '', url); } catch (e) { return false; /* a sandboxed frame: the view still works */ }
    here = history.state;
    if (push && push !== 'pane') sheetPushed = explorePushed = focusPushed = FIND.pushed = false; /* a place: what shows over it closes there, not by going back */
    tellAround();
    return !!push;
  }
  function tellAround() { /* the app's shell keeps the address bar in step: what is shown can be linked to */
    try { if (window.parent !== window) window.parent.postMessage({ type: 'place', hash: location.hash }, location.origin); } catch (e) { /* no parent of ours */ }
  }
  var carry = null; /* what was chosen in a mode that is being left by going back: it stays chosen */
  /* What each entry of the history holds: its depth (`at`); for a pane (the details, the opened map, Focus, search) `pane`, and the filter it was opened with (`had`); `inside`, for a Focus made in the opened map; `left`, the Focus under it that was left meanwhile. */
  var here = null; /* that, of the entry shown */
  function depth() { return (here && here.at) || 0; }
  function stamp(more) { here = Object.assign({}, history.state, more); try { history.replaceState(here, ''); } catch (e) { /* a sandboxed frame */ } }
  window.addEventListener('popstate', function () {
    var was = here, now = history.state, closed = !!(was && was.pane && now && now.at === was.at - 1);
    var chosen = S.only, kept = closed && S.only !== was.had ? S.only : null; /* what was chosen or cleared beside a pane stays so when it closes */
    var followed = !(now && typeof now.at === 'number'); /* an address, not a step in the page's own history */
    if (followed) stamp({ at: depth() + 1 }); else here = now;
    S.sel = ''; S.focus = ''; S.explore = ''; S.only = ''; S.box = 'all'; S.lens = OPENS_ON; S.approval = ''; S.log = S.kinds = S.oldest = ''; S.find = null;
    if (S.view === 'focus') S.view = 'all'; /* an address made in a focus says so: one that does not was made before it */
    readHash();
    var over = !!here.pane; /* what Close closes by going back: a place may show the details too, and Close leaves it where it is */
    FIND.pushed = over && S.find !== null;
    if (carry) { S.view = carry.view; S.show = carry.show; S.on = carry.on; S.refs = carry.refs; S.only = carry.only; carry = null; writeHash(); }
    if (kept !== null && kept !== S.only) { S.only = kept; writeHash(); }
    if (!followed && !inSessions() && S.only !== chosen) { S.only = chosen; writeHash(); } /* what waits for the map is what was chosen last, not when this place was left */
    if (closed && was.left && S.view === 'focus' && S.focus === was.left) { /* that one, not another it was opened over */
      S.view = 'all'; S.focus = ''; writeHash();
      if (here.pane) stamp({ left: was.left }); /* it may be under this pane too */
    }
    if (here.pane && was && here.at > was.at) stamp({ had: S.only }); /* gone forward to it: opened anew */
    sheetPushed = over && !!S.sel;
    explorePushed = over && !!S.explore && !S.sel && !here.inside; /* a Focus made in the opened map lies over the details it was made from: Close would go back to them */
    focusPushed = over && S.view === 'focus' && !S.sel && (!here.inside || !!S.explore);
    document.body.classList.toggle('exploring', !!S.explore);
    render();
    if (S.sel) { sheetFor(S.sel); } else hideSheet();
    tellAround();
  });

  /* ---------- times: always the source's, with its age beside it ---------- */
  var AS_OF = new Date(DOC.graph.as_of);
  function two(x) { return (x < 10 ? '0' : '') + x; }
  function clock(iso) {
    var d = new Date(iso);
    if (isNaN(d)) return '';
    var t = two(d.getHours()) + ':' + two(d.getMinutes());
    return d.toDateString() === new Date().toDateString() ? t : d.toLocaleDateString(undefined, { month: 'short', day: 'numeric' }) + ' ' + t;
  }
  function age(iso, from) {
    var d = new Date(iso);
    if (isNaN(d)) return '';
    var m = Math.max(0, Math.round(((from || new Date()) - d) / 60000));
    return m < 1 ? 'just now' : m < 60 ? m + ' min ago' : m < 1440 ? Math.round(m / 60) + ' h ago' : Math.round(m / 1440) + ' d ago';
  }
  var FRESH = { newer: false, checked: null };
  function tickAge() {
    var m = Math.round((new Date() - AS_OF) / 60000), old = m >= (CFG.stale_minutes || 10);
    var pill = $('fresh'), how = age(DOC.graph.as_of).replace(' ago', ''), foot = $('foot');
    var said = 'As of ' + new Date(DOC.graph.as_of).toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' }) + (m >= 1 ? ', ' + age(DOC.graph.as_of) : '') + '.';
    var every = CFG.every ? ' A new one usually arrives about every ' + Math.max(1, Math.round(CFG.every / 60)) + ' min.' : '';
    if (FRESH.newer) said += ' A newer snapshot is ready: tap the time at the top to load it.';
    else if (FRESH.checked) said += ' Checked at ' + clock(FRESH.checked.toISOString()) + ': this is the latest snapshot there is' + (MINE ? ', published at ' + clock(new Date(MINE).toISOString()) : '') + '.' + every + ' This page says when one does.';
    foot.textContent = said;
    if (pill.hasAttribute('data-pending')) return;
    pill.textContent = FRESH.newer ? 'New snapshot' : (old ? how + ' old' : clock(DOC.graph.as_of));
    pill.classList.toggle('stale', old && !FRESH.newer);
    pill.classList.toggle('new', FRESH.newer);
    pill.setAttribute('aria-label', FRESH.newer ? 'A newer snapshot is ready. Load it.' : (old ? 'This snapshot is ' + how + ' old, from ' + clock(DOC.graph.as_of) + '. Check for a newer one.' : 'Snapshot from ' + clock(DOC.graph.as_of) + '. Check for a newer one.'));
    if ((old || FRESH.newer) && pill.getAttribute('role') !== 'status') pill.setAttribute('role', 'status');
  }

  /* ---------- the sentence every lens starts with ---------- */
  function sentence() {
    var box = $('sentence');
    box.textContent = '';
    var why = { decision: 0, action: 0, question: 0 };
    asks().forEach(function (n) { why[n.data.why in why ? n.data.why : 'question'] += 1; }); /* less what the owner put away: the same number as the Asks chip */
    var mine = [[why.decision, 'decision', 'decisions'], [why.action, 'errand', 'errands']].filter(function (p) { return p[0]; })
      .map(function (p) { return p[0] + ' ' + (p[0] === 1 ? p[1] : p[2]); });
    var lead = mine.length ? mine.join(' and ') + (why.decision + why.action === 1 ? ' waits on you' : ' wait on you') : (why.question ? 'No decision or errand waits on you' : 'Nothing waits on you');
    var kept = BY_CLASS.needs.length - asks().length, unread = ANSWERS && inSessions() ? unreadCount() : 0, says = box;
    if (inSessions() && (asks().length || unread)) { /* over the sessions it is the way to what it counts: the inbox lists it */
      says = el('button', { type: 'button', class: 'say', on: { click: function () { press(this); goLens('inbox'); } } }, [el('span', {})]);
      box.appendChild(says);
      says = says.firstChild;
    }
    says.appendChild(el('b', { text: lead + (why.question ? ', and ' + why.question + (why.question === 1 ? ' question.' : ' questions.') : '.') }));
    if (inSessions() && kept) says.appendChild(document.createTextNode(' ' + kept + (kept === 1 ? ' ask' : ' asks') + ' put away.')); /* the strip counts sessions, their asks archived, deleted or not: without this the two numbers disagree */
    var end = says;
    if (unread) { /* one piece with the arrow, so that no line holds the arrow and half of it */
      says.appendChild(document.createTextNode(' '));
      says.appendChild(end = el('span', { class: 'say-end', text: unread + ' unread ' + (unread === 1 ? 'answer.' : 'answers.') }));
    }
    if (says !== box) {
      if (end === says) { /* then its last word is */
        var from = says.lastChild.nodeType === 3 ? says : says.lastChild, last = from.lastChild, at = last.data.lastIndexOf(' ') + 1;
        end = el('span', { class: 'say-end', text: last.data.slice(at) });
        last.data = last.data.slice(0, at);
        from.appendChild(end);
      }
      end.insertAdjacentHTML('beforeend', CHEVRON);
    }
    if (!inSessions()) box.appendChild(document.createTextNode(' ' + BY_CLASS.working.length + ' working, ' + BY_CLASS.closable.length + ' can be closed, ' + BY_CLASS.quiet.length + ' quiet.')); /* over the sessions, the strip says it */
  }

  /* ---------- the strip: every live session as one bar, each part of it a filter ---------- */
  function only() { return S.lens === 'map' && S.view === 'focus' ? '' : S.only; } /* the state chosen, where it counts: around one node, every state is drawn */
  function parts() { return CLASSES.filter(function (c) { return c !== 'gone' && BY_CLASS[c].length; }); }
  function strip() {
    var box = $('strip'), all = parts();
    box.textContent = '';
    box.hidden = !all.length;
    if (all.length === 1) { /* nothing to choose between, and nothing to compare */
      box.appendChild(el('span', { class: 'strip-part lone' }, partSays(all[0])));
      stripMarks();
      return;
    }
    box.appendChild(el('span', { class: 'strip-bar', 'aria-hidden': 'true' }, all.map(function (c) {
      var part = el('i', { class: c, 'data-part': c });
      part.style.flexGrow = BY_CLASS[c].length;
      return part;
    })));
    all.forEach(function (c) {
      var part = el('button', { type: 'button', class: 'strip-part', 'data-only': c, on: { click: function () { press(this); showOnly(only() === c ? '' : c); } } }, partSays(c));
      part.insertAdjacentHTML('beforeend', CROSS);
      box.appendChild(part);
    });
    stripMarks();
  }
  function partSays(c) {
    var n = BY_CLASS[c].length;
    return [el('span', { class: 'strip-n' }, [el('span', { class: 'dot ' + c }), el('b', { text: String(n) })]), ' ', el('span', { class: 'strip-w', text: c === 'needs' && n === 1 ? 'needs you' : CLASS_WORDS[c] })];
  }
  function those(c) { /* "the 14 that need you", "the 4 working" */
    var n = BY_CLASS[c].length;
    return 'the ' + n + (c === 'needs' ? (n === 1 ? ' that needs you' : ' that need you') : c === 'closable' ? ' that can be closed' : ' ' + CLASS_WORDS[c]);
  }
  function missing(out, what) { /* a view that cannot draw all that was asked for says so */
    if (!S.only) return;
    var drawn = new Set(out.nodes.map(function (n) { return n.id; })), n = BY_CLASS[S.only].filter(function (x) { return !drawn.has(x.id); }).length;
    if (n) out.note = n + ' of ' + those(S.only) + (n === 1 ? ' has ' : ' have ') + what + '.';
  }
  function stripMarks() { /* which part is chosen: written in place, so the key pressed keeps the keyboard */
    var c = only();
    document.body.classList.toggle('only', !!c);
    $('strip').querySelectorAll('[data-only]').forEach(function (b) { b.setAttribute('aria-pressed', String(b.getAttribute('data-only') === c)); });
    $('strip').querySelectorAll('[data-part]').forEach(function (b) { b.classList.toggle('off', !!c && b.getAttribute('data-part') !== c); });
    var chip = $('only-chip'); /* the opened map has no room for the strip: its filter is one chip in the row of its keys */
    chip.textContent = '';
    chip.hidden = !c;
    if (!c) return;
    chip.setAttribute('aria-label', 'Only ' + those(c) + ': show all');
    chip.appendChild(el('span', { class: 'dot ' + c }));
    chip.appendChild(el('b', { text: String(BY_CLASS[c].length) }));
    chip.insertAdjacentHTML('beforeend', CROSS);
  }
  function showOnly(c) {
    var around = S.lens === 'map' && S.view === 'focus';
    S.only = c;
    if (around) { if (S.sel && here && here.pane) stamp({ left: S.focus }); S.view = 'all'; S.focus = ''; writeHash(); render(); $('strip').querySelector('[data-only="' + c + '"]').focus({ preventScroll: true }); return; } /* asked of every session, not of what is around one */
    writeHash();
    stripMarks();
    if (S.lens === 'board') drawBoard();
    else if (S.view === 'all' && cy) dim(); /* the Overview draws every session: nothing moves, the others fade */
    else drawMap();
  }
  function dim() { /* fades what the strip leaves out, and hides its rows under the map */
    var c = only();
    if (cy) cy.batch(function () {
      cy.elements().removeClass('off');
      cy.nodes('[type="box"][name]').forEach(function (box) { /* the Overview's group names count what is looked for: who waits, or the state chosen */
        var n = box.children('[type="session"]').filter(function (x) { return x.data('cls') === (c || 'needs'); }).length;
        box.data('label', box.data('name') + (n ? ' \u00b7 ' + n : ''));
      });
      if (!c) return;
      cy.nodes('[type="session"]').filter(function (n) { return n.data('cls') !== c; }).addClass('off');
      cy.nodes('[type="bundle"]').filter(function (n) { return !((bundles[n.id()] || {}).members || []).some(function (id) { return cls(N.get(id)) === c; }); }).addClass('off');
      cy.edges().filter(function (e) { return e.source().hasClass('off') || e.target().hasClass('off'); }).addClass('off');
    });
    var left = 0;
    $('rest').querySelectorAll('[data-cls]').forEach(function (row) { row.hidden = !!c && row.getAttribute('data-cls') !== c; left += row.hidden ? 0 : 1; });
    $('rest').hidden = !left;
  }
  function linked(text) { /* a line of text, its owner/repo#N references as links */
    var out = document.createDocumentFragment(), re = /\b([A-Za-z0-9_.-]+)\/([A-Za-z0-9_.-]+)#(\d+)\b/g, last = 0, m;
    while ((m = re.exec(text))) {
      out.appendChild(document.createTextNode(text.slice(last, m.index)));
      out.appendChild(el('a', { href: 'https://github.com/' + m[1] + '/' + m[2] + '/issues/' + m[3], target: '_blank', rel: 'noopener noreferrer', text: m[0] }));
      last = m.index + m[0].length;
    }
    out.appendChild(document.createTextNode(text.slice(last)));
    return out;
  }
  function says(n) { return n.data.group === 'assistant' ? 'assistant' : CLASS_WORDS[cls(n)]; } /* the word for one session */
  function rowAsk(n) { return n.data.action || plainAsk(n); } /* an ask's row leads with what to do, when the report wrote that; its details hold the session's own words */
  function plainAsk(n) { return String(n.data.ask || n.data.state || n.data.waiting_for || '').replace(/^[\s\-–•*]+/, '').replace(/^owner( items?)?:\s*/i, ''); }

  /* ---------- the details sheet: one node, what it says, what it is linked to ---------- */
  function press(button) { button.setAttribute('data-pressed', ''); setTimeout(function () { button.removeAttribute('data-pressed'); }, 160); }
  function chip(text, kind) { return el('span', { class: 'chip ' + (kind || ''), text: text }); }
  function nodeRow(id, note) {
    var n = N.get(id);
    var kind = n.type === 'session' ? cls(n) : n.type;
    return el('button', { class: 'rel-row', type: 'button', on: { click: function () { select(id, true); } } }, [
      el('span', { class: 'dot ' + kind }), el('span', { class: 'rel-name', text: label(id) }), note ? el('span', { class: 'rel-note', text: note }) : null]);
  }
  function section(title, ids, noteOf, limit) {
    if (!ids.length) return null;
    var box = el('div', { class: 'rel-sec' }, [el('h4', { text: title + (ids.length > 1 ? ' (' + ids.length + ')' : '') })]);
    var cap = limit || 6;
    ids.slice(0, cap).forEach(function (id) { box.appendChild(nodeRow(id, noteOf ? noteOf(id) : '')); });
    if (ids.length > cap) {
      var rest = el('details', { class: 'more' }, [el('summary', { text: (ids.length - cap) + ' more' })]);
      ids.slice(cap).forEach(function (id) { rest.appendChild(nodeRow(id, noteOf ? noteOf(id) : '')); });
      box.appendChild(rest);
    }
    return box;
  }
  function uniq(list) { return Array.from(new Set(list)); }
  function sheetFor(id) {
    var body = $('sheet-body');
    body.textContent = '';
    if (id.indexOf('bundle:') === 0) { return bundleSheet(id, body); }
    var n = N.get(id);
    if (!n) return closeSheet();
    var d = n.data, kind = n.type === 'session' ? cls(n) : n.type;
    body.appendChild(el('div', { class: 'sheet-head' }, [el('span', { class: 'dot big ' + kind }), el('h3', { text: d.label || id }),
      chip(n.type === 'session' ? says(n) : n.type, kind)]));
    var said = d.ask || d.state || d.waiting_for;
    if (d.action) body.appendChild(el('p', { class: 'said todo' }, [linked(d.action), el('span', { class: 'gen-tag', text: 'summary, not its words' })]));
    if (said) {
      body.appendChild(el('p', { class: 'said' + (d.whole ? ' whole' : '') }, [d.said_at ? el('time', { text: clock(d.said_at) + ' · ' + age(d.said_at) + ' ' }) : null, linked(d.whole || plainAsk(n))]));
    }
    var facts = [];
    if (n.type === 'session') { if (d.model) facts.push(d.model); if (d.status) facts.push(d.status + (d.since ? ' since ' + clock(d.since) : '')); if (MACHINES.length && d.machine) facts.push('on ' + d.machine); }
    if (d.path) facts.push(d.path);
    if (d.state && n.type !== 'session') facts.push(d.state);
    if (facts.length) body.appendChild(el('p', { class: 'facts', text: facts.join(' · ') }));
    var acts = el('div', { class: 'acts' });
    /* Only a web address becomes a link: a reference is text a session wrote. */
    if (/^https?:\/\//i.test(d.url || '')) { acts.appendChild(el('a', { class: 'btn', href: d.url, target: '_blank', rel: 'noopener noreferrer', text: n.type === 'session' ? 'Open session' : 'Open' })); acts.lastChild.insertAdjacentHTML('beforeend', EXTERNAL); }
    acts.appendChild(el('button', { class: 'btn', type: 'button', text: 'Focus here', on: { click: function () { press(this); hideSheet(); sheetPushed = false; S.lens = 'map'; S.view = 'focus'; S.focus = id; focusPushed = writeHash('pane'); if (exploring()) { explorePushed = false; if (focusPushed) stamp({ inside: true }); } render(); } } }));
    if (logName(id)) acts.appendChild(el('button', { class: 'btn', type: 'button', id: 'to-log', text: 'Log', on: { click: function () { press(this); openLog(id); } } }));
    body.appendChild(acts);
    var t = function (type, dir) { return (dir === 'in' ? ins(type, id).map(function (l) { return l.source; }) : outs(type, id).map(function (l) { return l.target; })); };
    var linkAge = function (type, dir) { return function (other) { var l = (dir === 'in' ? ins(type, id) : outs(type, id)).filter(function (x) { return (dir === 'in' ? x.source : x.target) === other; })[0]; return l && l.data.at ? age(l.data.at) : (l && l.data.count ? l.data.count + '×' : ''); }; };
    if (n.type === 'session') {
      [section('Works on', uniq(t('works_on').concat(t('works_on').length ? [] : t('works_in')))),
        section('Also changes', t('changes'), linkAge('changes')),
        section('Started by', t('spawned', 'in')), section('Started', t('spawned'), null, 5),
        section('Messaged', t('messaged'), linkAge('messaged')), section('Messaged by', t('messaged', 'in'), linkAge('messaged', 'in')),
        section('Same repository as', uniq(t('same_repo').concat(t('same_repo', 'in')))),
        section('Refers to the same thing as', uniq(t('same_reference').concat(t('same_reference', 'in')))),
        section('Refers to', t('mentions'), linkAge('mentions'), 5)].forEach(function (s) { if (s) body.appendChild(s); });
    } else if (n.type === 'owner') {
      [section('Waiting on you', t('waits_on_owner', 'in').sort(function (a, b) { return byInterest(N.get(a), N.get(b)); }), linkAge('waits_on_owner', 'in'), 8),
        section('You asked', t('told'), linkAge('told'))].forEach(function (s) { if (s) body.appendChild(s); });
    } else {
      var here = uniq(t('works_on', 'in').concat(t('changes', 'in')).concat(t('works_in', 'in')).concat(t('mentions', 'in')).concat(t('runs_on', 'in')));
      here.sort(function (a, b) { return byInterest(N.get(a), N.get(b)); });
      [section(n.type === 'repo' || n.type === 'folder' || n.type === 'machine' ? 'Sessions here' : 'Referred to by', here, function (s) { return says(N.get(s)); }, 8),
        section('Folders', t('in_repo', 'in')), section('Repository', t('in_repo'))].forEach(function (s) { if (s) body.appendChild(s); });
    }
    openSheet();
  }
  function bundleSheet(id, body) {
    var b = bundles[id];
    if (!b) return closeSheet();
    body.appendChild(el('div', { class: 'sheet-head' }, [el('h3', { text: b.title })]));
    body.appendChild(el('div', { class: 'acts' }, [el('button', { class: 'btn', type: 'button', text: 'Show these on the map', on: { click: function () { press(this); b.members.forEach(function (m) { expanded.add(m); }); closeSheet(); render(); } } })]));
    body.appendChild(section('Sessions', b.members, function (s) { return says(N.get(s)); }, 12));
    openSheet();
  }
  var sheetPushed = false, focusPushed = false;
  var cameFrom = null;
  function backdrop() { $('backdrop').hidden = $('sheet').hidden && $('layers').hidden; }
  function openSheet() {
    if ($('sheet').hidden) cameFrom = document.activeElement;
    $('layers').hidden = true; $('sheet').hidden = false; document.body.classList.add('sheet-open'); backdrop();
    var head = $('sheet-body').querySelector('h3');
    if (head) { head.setAttribute('tabindex', '-1'); head.focus({ preventScroll: true }); }
  }
  function hideSheet() {
    var was = !$('sheet').hidden;
    $('sheet').hidden = true; document.body.classList.remove('sheet-open'); S.sel = ''; if (cy) cy.$(':selected').unselect(); backdrop();
    if (was && cameFrom && cameFrom.focus && document.contains(cameFrom)) cameFrom.focus({ preventScroll: true });
    cameFrom = null;
  }
  function layersOpen(open) { if (open && !$('sheet').hidden) closeSheet(); $('layers').hidden = !open; backdrop(); }
  function closeSheet() {
    if ($('sheet').hidden) return;
    if (sheetPushed) { sheetPushed = false; try { history.back(); return; } catch (e) { /* fall through */ } }
    hideSheet();
    writeHash();
  }
  function select(id, centre) {
    var fresh = !S.sel;
    S.sel = id;
    sheetFor(id);
    if (fresh) sheetPushed = writeHash('pane'); else writeHash();
    if (!cy || S.lens !== 'map') return;
    var node = cy.getElementById(id);
    if (!node.length && N.has(id) && N.get(id).type === 'session') { expanded.add(id); drawMap(); node = cy.getElementById(id); }
    cy.$(':selected').unselect();
    if (!node.length) return;
    node.select();
    var at = node.renderedPosition(), st = stage();
    if (still()) return;
    if (narrow(st) && at.y > st.h * 0.3) cy.animate({ panBy: { x: 0, y: st.h * 0.22 - at.y } }, { duration: 220 });
    else if (centre) cy.animate({ center: { eles: node } }, { duration: 250 });
  }

  /* ---------- the map: which nodes a view shows, and where each goes ---------- */
  var cy = null, bundles = {}, explorePushed = false, lastTall = false, drawnAt = 0, closest = 1.15, fitted = null; /* closest: how large a drawing with room to spare is drawn; fitted: where the last fit left it, and in what width */
  var WIDE = window.matchMedia ? window.matchMedia('(min-width: 60rem)') : { matches: true };
  var ROOM = window.matchMedia ? [[53, 5], [46, 4]].map(function (r) { return { asks: r[1], in: window.matchMedia('(min-width: 60rem) and (min-height: ' + r[0] + 'rem)') }; }) : []; /* how many asks leave the answers on a wide window's first screen */
  function asksShown() { var room = ROOM.filter(function (r) { return r.in.matches; })[0]; return room ? room.asks : 3; }
  function exploring() { return document.body.classList.contains('exploring'); }
  function still() { return !WIDE.matches && !exploring(); } /* the map is a picture: it takes no gesture */
  function gestures() {
    var on = !still();
    $('touch').hidden = on;
    $('fit').hidden = !on;
    $('explore').hidden = on;
    $('explore-close').hidden = !exploring();
    if (!cy) return;
    $('zoom-in').hidden = $('zoom-out').hidden = !on;
    cy.userPanningEnabled(on); cy.userZoomingEnabled(on); cy.autoungrabify(!WIDE.matches);
  }
  function explore(open, fromHistory) {
    if (open === exploring()) return;
    if (open) { explorePushed = false; S.explore = '1'; if (!fromHistory) explorePushed = writeHash('pane'); }
    else if (!fromHistory && explorePushed) { explorePushed = false; if (S.view !== 'focus') carry = { view: S.view, show: S.show, on: S.on.slice(), refs: S.refs, only: S.only }; history.back(); return; }
    else { S.explore = ''; if (here && here.inside) focusPushed = false; /* going back would open the map again */ if (!fromHistory) writeHash(); }
    document.body.classList.toggle('exploring', open);
    gestures();
    drawMap();
    (open ? $('explore-close') : $('explore')).focus();
  }
  function hit(x, y) { /* what a tap means: a mark of the box it fell in, else that box, else the nearest mark within a thumb's reach */
    var inside = null, best = null, bestD = 34;
    cy.nodes('[type = "box"]').forEach(function (n) {
      var b = n.renderedBoundingBox({ includeLabels: true });
      if (!inside && x >= b.x1 && x <= b.x2 && y >= b.y1 && y <= b.y2) inside = n;
    });
    if (inside) bestD = 15;
    (inside ? inside.children() : cy.nodes('[type != "box"]')).forEach(function (n) {
      var q = n.renderedPosition(), dd = Math.hypot(q.x - x, q.y - y);
      if (dd < bestD) { bestD = dd; best = n.id(); }
    });
    return best || (inside ? inside.data('of') || '' : '');
  }
  function stage() { var b = $('cy').getBoundingClientRect(); return { w: Math.max(b.width, 300), h: Math.max(b.height, 320) }; }
  function narrow(st) { return st.w < 560; }
  function ringOf(rx, ry, tight) {
    /* Places around an ellipse where labels fit: close together where the ring runs up
       and down (labels sit beside the nodes and stack), far apart where it runs across. */
    var M = 720, cum = [0], th = [], i;
    for (i = 0; i <= M; i++) th.push(-Math.PI / 2 + 2 * Math.PI * i / M);
    for (i = 0; i < M; i++) {
      var t = (th[i] + th[i + 1]) / 2, dx = -rx * Math.sin(t), dy = ry * Math.cos(t), len = Math.hypot(dx, dy) || 1;
      cum.push(cum[i] + len * (2 * Math.PI / M) / (tight + 64 * Math.abs(dx / len)));
    }
    return {
      room: cum[M],
      at: function (frac) {
        var want = (((frac % 1) + 1) % 1) * cum[M], lo = 0, hi = M;
        while (hi - lo > 1) { var mid = (lo + hi) >> 1; if (cum[mid] <= want) lo = mid; else hi = mid; }
        return th[lo] + (th[hi] - th[lo]) * (want - cum[lo]) / ((cum[hi] - cum[lo]) || 1);
      }
    };
  }
  function sessionRing(st, grow) {
    var slim = narrow(st), g = grow || 1;
    var RX = (st.w / 2 - (slim ? 106 : 118)) * g, RY = (st.h / 2 - (slim ? 70 : 92)) * g, k = slim ? 1 : 0.6;
    return { RX: RX, RY: RY, k: k, slim: slim, ring: ringOf(RX * k, RY * k, slim ? 40 : 30) };
  }
  function ringRoom(st) { var r = sessionRing(st); return Math.max(6, Math.min(Math.floor(r.ring.room), r.slim ? 16 : 40)); }
  function visibleSessions(room) {
    var live = SESSIONS.filter(function (n) { return cls(n) !== 'gone' && (!S.only || cls(n) === S.only || n.id === S.sel); }), picked; /* and the one looked at, wherever it was picked */
    if (S.show === 'all') picked = live;
    else if (S.only) picked = S.show === 'more' ? live : BY_CLASS[S.only].slice(0, room || 18);
    else if (S.show === 'more') picked = live.filter(function (n) { var c = cls(n); return n.data.interest >= SHOW.more || c === 'working' || c === 'needs'; });
    else {
      room = room || 18;
      var working = BY_CLASS.working.slice(0, Math.max(2, Math.round(room * 0.25)));
      var needs = BY_CLASS.needs.slice(0, Math.max(room - working.length, 3));
      picked = needs.concat(working.slice(0, Math.max(room - needs.length, 2)));
    }
    var ids = new Set(picked.map(function (n) { return n.id; }));
    live.forEach(function (n) { if ((expanded.has(n.id) || n.id === S.sel) && !ids.has(n.id)) picked.push(n); });
    return picked.sort(byInterest);
  }
  function side(th) { var c = Math.cos(th); return Math.abs(c) > 0.5 ? { lh: c > 0 ? 'right' : 'left' } : { lv: Math.sin(th) < 0 ? 'top' : 'bottom' }; }
  function bundle(key, members, title, x, y, out, text) {
    if (!members.length) return;
    var id = 'bundle:' + key, words = text || ('+' + members.length + ' ' + title.replace(/^\d+ more /, ''));
    bundles[id] = { members: members.map(function (m) { return m.id || m; }), title: title };
    out.nodes.push({ id: id, type: 'bundle', label: words, x: x, y: y, w: 7 * words.length + 18 });
  }
  function addSession(n, x, y, out, parent, extra) {
    out.nodes.push(Object.assign({ id: n.id, type: 'session', cls: cls(n), why: n.data.why || '', label: n.data.label, x: x, y: y, size: 20 + 12 * n.data.interest, parent: parent }, extra || {}));
  }
  function addOther(id, x, y, out, extra) {
    var n = N.get(id);
    out.nodes.push(Object.assign({ id: id, type: n.type, label: n.data.label || id, x: x, y: y }, extra || {}));
  }
  function portrait() { var st = stage(); return st.h > st.w * 1.15; }
  function restBundles(shown, out) {
    var seen = new Set(shown.map(function (n) { return n.id; }));
    out.rest = [];
    ['needs', 'working', 'closable', 'quiet'].forEach(function (c) {
      var rest = BY_CLASS[c].filter(function (n) { return !seen.has(n.id); });
      if (!rest.length) return;
      var id = 'bundle:rest-' + c;
      bundles[id] = { members: rest.map(function (n) { return n.id; }), title: rest.length + ' more ' + CLASS_WORDS[c] };
      var words = CLASS_WORDS[c].replace('need you', rest.length === 1 ? 'needs you' : 'need you');
      out.rest.push([id, rest.length + ' ' + words, c, rest.length + ' more ' + words + ', not drawn']);
    });
  }
  function viewPlaces() {
    var out = { nodes: [], edges: [] }, st = stage(), shown = visibleSessions(Math.max(8, Math.floor(st.w * st.h / 16000))), groups = {};
    shown.forEach(function (n) { var p = placeOf(n.id) || 'none'; (groups[p] = groups[p] || []).push(n); });
    var keys = Object.keys(groups).sort(function (a, b) { return (groups[b].length - groups[a].length) || (label(a) < label(b) ? -1 : 1); });
    var cw = 96, ch = 66, pad = 22, wrap = Math.max(st.w - 40, 300) * Math.max(1, Math.sqrt(shown.length * 16000 / (st.w * st.h))), x = 0, y = 0, rowH = 0;
    keys.forEach(function (p) {
      var members = groups[p], cols = Math.min(members.length, Math.max(1, Math.round(Math.sqrt(members.length * (portrait() ? 0.8 : 1.6)))));
      var rows = Math.ceil(members.length / cols), w = cols * cw, h = rows * ch;
      if (x && x + w > wrap) { x = 0; y += rowH + pad * 2.4; rowH = 0; }
      var parent = p === 'none' ? null : 'box:' + p;
      if (parent) out.nodes.push({ id: parent, type: 'box', label: label(p), of: p });
      members.forEach(function (n, i) { addSession(n, x + (i % cols) * cw + cw / 2, y + Math.floor(i / cols) * ch + ch / 2, out, parent); });
      x += w + pad * 1.6; rowH = Math.max(rowH, h);
    });
    crossLinks(shown, out, ['messaged', 'spawned']);
    restBundles(shown, out);
    return out;
  }
  function viewAll() {
    var out = { nodes: [], edges: [] }, st = stage(), groups = {}, calm = [];
    var live = SESSIONS.filter(function (n) { return cls(n) !== 'gone'; });
    live.forEach(function (n) { var p = placeOf(n.id) || 'none'; (groups[p] = groups[p] || []).push(n); });
    var tally = function (list, c) { return list.filter(function (n) { return cls(n) === c; }).length; };
    var keys = Object.keys(groups).filter(function (p) {
      if (tally(groups[p], 'needs') || tally(groups[p], 'working')) return true;
      calm = calm.concat(groups[p]);
      return false;
    }).sort(function (a, b) { return label(a).toLowerCase() < label(b).toLowerCase() ? -1 : 1; });
    var order = { needs: 0, working: 1, closable: 2, quiet: 3 }, cell = 24, pad = 30, gap = pad + 20, boxes = [];
    function widthOf(b, wrap) { return Math.max(b.cols * cell, Math.min(6.7 * b.name.length + 8, wrap - pad)); }
    function flow(wrap, each) { /* the boxes in rows no longer than wrap, those of as many boxes in line with each other; how wide and how tall that is */
      var rows = [[]], cols = [], x = 0, y = 0, wide = 0;
      boxes.forEach(function (b) {
        var w = widthOf(b, wrap);
        if (x && x + w > wrap) { rows.push([]); x = 0; }
        rows[rows.length - 1].push({ b: b, w: w }); x += w + pad;
      });
      rows.forEach(function (row) { if (row.length === rows[0].length) row.forEach(function (it, i) { cols[i] = Math.max(cols[i] || 0, it.w); }); });
      var even = WIDE.matches || cols.reduce(function (sum, w) { return sum + w + pad; }, -pad) <= wrap; /* a phone has no width to give for it */
      rows.forEach(function (row) {
        var line = even && row.every(function (it, i) { return it.w <= cols[i]; }), tall = 0;
        x = 0;
        row.forEach(function (it, i) {
          var room = line ? cols[i] : it.w;
          if (each) each(it.b, x + (room - it.w) / 2, y, it.w);
          wide = Math.max(wide, x + room); x += room + pad; tall = Math.max(tall, it.b.rows * cell);
        });
        y += tall + gap;
      });
      return { w: wide, h: y - gap };
    }
    function best() { /* the wrap that lets a wide window show the drawing largest */
      var from = 0, to = 0, found = 0, most = 0;
      boxes.forEach(function (b) { var w = widthOf(b, Infinity); from = Math.max(from, w); to += w + pad; });
      for (var i = 0; i <= 40; i += 1) {
        var wrap = from + (to - from) * i / 40, size = flow(wrap), z = Math.min(st.w / (size.w + pad), st.h / (size.h + gap));
        if (z > most) { most = z; found = wrap; }
      }
      return found;
    }
    function box(id, name, members, of, bare) {
      members.sort(function (a, b) { return (order[cls(a)] - order[cls(b)]) || byInterest(a, b); });
      var cols = Math.min(members.length, Math.max(2, Math.ceil(Math.sqrt(members.length * 1.8)))), rows = Math.ceil(members.length / cols);
      boxes.push({ id: id, name: name, members: members, of: of, bare: bare || name, cols: cols, rows: rows });
    }
    function put(b, x, y, w) {
      var cols = b.cols;
      out.nodes.push({ id: b.id, type: 'box', label: b.name, name: b.bare, of: b.of, tight: 1, tw: w + 14 });
      b.members.forEach(function (n, i) {
        var c = cls(n);
        addSession(n, x + (w - cols * cell) / 2 + (i % cols) * cell + cell / 2, y + Math.floor(i / cols) * cell + cell / 2, out, b.id, { dot: 1, px: 12, pw: 240, ph: 'center', size: c === 'needs' ? 17 : c === 'working' ? 15 : 11 });
      });
    }
    keys.forEach(function (p) {
      var asks = tally(groups[p], 'needs'), name = p === 'none' ? 'no folder' : label(p);
      box('box:' + p, asks ? name + ' · ' + asks : name, groups[p], p === 'none' ? '' : p, name);
    });
    if (calm.length) {
      bundles['bundle:calm'] = { members: calm.map(function (n) { return n.id; }), title: calm.length + ' sessions quiet or done in ' + (Object.keys(groups).length - keys.length) + ' other places' };
      box('box:calm', 'quiet or done elsewhere', calm, 'bundle:calm');
    }
    out.closest = 1.8;
    flow(WIDE.matches ? best() : Math.max(st.w - 16, 300), put);
    out.tall = 1; /* a phone's frame grows to the drawing */
    return out;
  }
  function crossLinks(shown, out, types) {
    var ids = new Set(shown.map(function (n) { return n.id; }));
    types.concat(S.on).forEach(function (type) {
      shown.forEach(function (n) {
        outs(type, n.id).forEach(function (l) { if (ids.has(l.target)) out.edges.push({ s: l.source, t: l.target, type: type, conf: l.data.confidence, sym: l.data.symmetric }); });
      });
    });
  }
  function viewFamily() {
    var out = { nodes: [], edges: [] }, floor = SHOW[S.show], slot = 0, dx = portrait() ? 150 : 210, dy = 40;
    var kids = function (id) { return outs('spawned', id).map(function (l) { return N.get(l.target); }).filter(Boolean); };
    var roots = SESSIONS.filter(function (n) { return !ins('spawned', n.id).length && kids(n.id).length; }).sort(byInterest);
    function place(n, depth) {
      var all = kids(n.id).sort(byInterest);
      var keep = all.filter(function (k) { return k.data.interest >= floor || expanded.has(k.id) || kids(k.id).length || (S.only && cls(k) === S.only); });
      var rest = all.filter(function (k) { return keep.indexOf(k) < 0; });
      var first = slot;
      keep.forEach(function (k) { place(k, depth + 1); out.edges.push({ s: n.id, t: k.id, type: 'spawned', tree: 1, conf: (ins('spawned', k.id)[0] || { data: {} }).data.confidence }); });
      if (rest.length) {
        var words = CLASSES.map(function (c) { var m = rest.filter(function (k) { return cls(k) === c; }).length; return m ? m + ' ' + CLASS_WORDS[c] : ''; }).filter(Boolean).join(', ');
        var text = '+' + rest.length + ': ' + words;
        bundle('kids-' + n.id, rest, rest.length + ' more started by ' + n.data.label, (depth + 1) * dx + (7 * text.length + 18) / 2 - 12, slot * dy, out, text);
        out.edges.push({ s: n.id, t: 'bundle:kids-' + n.id, type: 'spawned', tree: 1, conf: 'recorded' });
        slot += 1;
      }
      var y = slot === first ? slot++ * dy : (first + slot - 1) / 2 * dy;
      out.nodes.push(Object.assign({ id: n.id, type: 'session', cls: cls(n), why: n.data.why || '', label: n.data.label, x: depth * dx, y: y, size: 20 + 12 * n.data.interest }, all.length ? { lv: 'top' } : { side: true }));
    }
    roots.forEach(function (r) { place(r, 0); slot += 0.6; });
    missing(out, 'no family');
    return out;
  }
  function viewTalk() {
    var out = { nodes: [], edges: [] }, ids = new Set(), pairs = [];
    ['messaged', 'told'].forEach(function (type) {
      Object.keys(OUT[type] || {}).forEach(function (src) { OUT[type][src].forEach(function (l) { ids.add(l.source); ids.add(l.target); pairs.push(l); }); });
    });
    ids.delete(OWNER);
    var list = Array.from(ids).map(function (id) { return N.get(id); }).filter(Boolean).sort(function (a, b) { return a.data.label < b.data.label ? -1 : 1; });
    var st = stage(), R = sessionRing(st, 1), grow = Math.max(1, list.length / Math.max(R.ring.room, 1));
    R = sessionRing(st, grow);
    if (pairs.some(function (l) { return l.source === OWNER; })) addOther(OWNER, 0, 0, out, { size: 44 });
    list.forEach(function (n, i) { var th = R.ring.at(i / list.length); addSession(n, R.RX * R.k * Math.cos(th), R.RY * R.k * Math.sin(th), out, null, side(th)); });
    pairs.forEach(function (l) { out.edges.push({ s: l.source, t: l.target, type: l.type, conf: l.data.confidence, count: l.data.count }); });
    out.empty = list.length ? '' : 'No message between sessions is on record yet.';
    if (list.length) missing(out, 'no message');
    return out;
  }
  function viewFree() {
    var out = { nodes: [], edges: [] }, st = stage(), shown = visibleSessions(ringRoom(st)), R = sessionRing(st, 1), places = new Set();
    if (N.has(OWNER)) addOther(OWNER, 0, 0, out, { size: 44 });
    shown.forEach(function (n, i) { /* where each starts: the layout moves them */
      var at = R.ring.at(i / shown.length), p = placeOf(n.id), x = R.RX * R.k * Math.cos(at), y = R.RY * R.k * Math.sin(at);
      addSession(n, x, y, out);
      if (cls(n) === 'needs' && N.has(OWNER)) out.edges.push({ s: n.id, t: OWNER, type: 'waits_on_owner', conf: (outs('waits_on_owner', n.id)[0] || { data: {} }).data.confidence || 'observed' });
      if (!p) return;
      if (!places.has(p)) { places.add(p); addOther(p, x / 2, y / 2, out); }
      out.edges.push({ s: n.id, t: p, type: 'works_on', conf: placeHow(n.id) });
    });
    crossLinks(shown, out, ['messaged', 'spawned']);
    restBundles(shown, out);
    out.layout = 'cose';
    return out;
  }
  function viewFocus() {
    /* One node in the middle, what it is linked to around it, and what those are linked to
       beyond: drawn as the paths that lead out from the middle, not every link among them.
       A neighbour with many links of its own (a dispatcher, the owner) is shown and not opened. */
    var out = { nodes: [], edges: [] }, start = N.has(S.focus) ? S.focus : OWNER;
    var types = Object.keys(LINK_TYPES).filter(function (t) { return (LINK_TYPES[t].how === 'read' && t !== 'runs_on' && t !== 'works_in') || t === 'works_on' || S.on.indexOf(t) >= 0; });
    var ring = [[start]], seen = new Set([start]), CAP = Math.max(10, ringRoom(stage()) + 6), HUB = 12, shut = [];
    function near(id) {
      var found = [];
      types.forEach(function (type) {
        outs(type, id).forEach(function (l) { found.push({ o: l.target, e: { s: l.source, t: l.target, type: type, conf: l.data.confidence } }); });
        ins(type, id).forEach(function (l) { found.push({ o: l.source, e: { s: l.source, t: l.target, type: type, conf: l.data.confidence } }); });
      });
      return found.filter(function (f) { var n = N.get(f.o); return n && !(n.type === 'folder' && outs('in_repo', f.o).length); });
    }
    for (var hop = 0; hop < 2; hop++) {
      var next = [], edges = {};
      ring[hop].forEach(function (id) {
        var around = near(id);
        if (hop && uniq(around.map(function (f) { return f.o; })).length > HUB) { shut.push(label(id)); return; }
        around.forEach(function (f) {
          var n = N.get(f.o);
          if (!S.refs && (hop || n.type === 'doc') && (n.type === 'issue' || n.type === 'pr' || n.type === 'doc')) return;
          if (seen.has(f.o) && next.indexOf(f.o) < 0) { if (!hop || ring[hop].indexOf(f.o) < 0) return; }
          if (!seen.has(f.o)) { seen.add(f.o); next.push(f.o); }
          (edges[f.o] = edges[f.o] || []).push(f.e);
        });
      });
      next.sort(function (a, b) { return byInterest(N.get(a), N.get(b)); });
      ring.push(next.slice(0, CAP));
      ring[hop + 1].forEach(function (id) { (edges[id] || []).forEach(function (e) { out.edges.push(e); }); });
      if (next.length > CAP) ring.overflow = (ring.overflow || 0) + next.length - CAP;
    }
    var st = stage(), slim = narrow(st), mx = slim ? 106 : 130, my = slim ? 70 : 92;
    var base = ringOf(st.w / 2 - mx, st.h / 2 - my, slim ? 40 : 30).room, grow = Math.max(1, ring[2].length / Math.max(base, 1), ring[1].length / Math.max(base * 0.5, 1));
    ring.forEach(function (ids, hop) {
      var k = [0, ring[2].length ? 0.5 : 1, 1][hop], rx = (st.w / 2 - mx) * grow * k, ry = (st.h / 2 - my) * grow * k, around = ringOf(rx || 1, ry || 1, slim ? 40 : 30);
      ids.forEach(function (id, i) {
        var th = around.at((i + (hop === 2 ? 0.5 : 0)) / Math.max(ids.length, 1)), n = N.get(id);
        var x = rx * Math.cos(th), y = ry * Math.sin(th), where = hop === 2 || (hop === 1 && !ring[2].length) ? side(th) : (hop ? { lv: Math.sin(th) < 0 ? 'top' : 'bottom' } : null);
        if (n.type === 'session') addSession(n, x, y, out, null, where); else addOther(id, x, y, out, Object.assign(id === start ? { size: 44 } : {}, where || {}));
      });
    });
    out.note = 'Around ' + label(start) + '.' + (shut.length ? ' Not opened further: ' + uniq(shut).join(', ') + '.' : '') + (ring.overflow ? ' ' + ring.overflow + ' more not drawn.' : '');
    return out;
  }
  var BUILD = { all: viewAll, places: viewPlaces, family: viewFamily, talk: viewTalk, free: viewFree, focus: viewFocus };

  /* ---------- drawing ---------- */
  function token(name) { return getComputedStyle(document.documentElement).getPropertyValue(name).trim(); }
  function style() {
    var ink = token('--ink'), soft = token('--ink-soft'), rule = token('--rule'), surface = token('--surface'), ground = token('--ground');
    var needs = token('--needs'), accent = token('--accent'), free = token('--free'), waits = token('--waits'), unsure = token('--unsure');
    var font = token('--mono') || 'monospace';
    return [
      { selector: 'node', style: { 'label': 'data(label)', 'font-family': font, 'font-size': 11, 'color': ink, 'text-valign': 'bottom', 'text-margin-y': 4, 'text-wrap': 'ellipsis', 'text-max-width': WIDE.matches ? 150 : 96, 'min-zoomed-font-size': 6, 'width': 'data(size)', 'height': 'data(size)', 'background-color': waits, 'border-width': 0, 'text-outline-color': ground, 'text-outline-width': 2, 'text-outline-opacity': 0.9 } },
      { selector: 'node[lv="top"]', style: { 'text-valign': 'top', 'text-margin-y': -4 } },
      { selector: 'node[lh="right"]', style: { 'text-valign': 'center', 'text-halign': 'right', 'text-margin-x': 5, 'text-margin-y': 0 } },
      { selector: 'node[lh="left"]', style: { 'text-valign': 'center', 'text-halign': 'left', 'text-margin-x': -5, 'text-margin-y': 0 } },
      { selector: 'node[?dot]', style: { 'label': '', 'text-margin-y': 2 } }, /* the marks stand closer than names are long */
      { selector: 'node[?dot].named, node[?dot]:selected', style: { 'label': 'data(label)', 'font-size': 'data(px)', 'text-max-width': 'data(pw)', 'text-halign': 'data(ph)', 'text-background-color': surface, 'text-background-opacity': 1, 'text-background-padding': 2, 'z-compound-depth': 'top', 'z-index': 9 } },
      { selector: 'node[?tight]', style: { 'padding': 7, 'text-max-width': 'data(tw)', 'compound-sizing-wrt-labels': 'exclude' } },
      { selector: 'node[?two]', style: { 'text-wrap': 'wrap', 'line-height': 1.15 } },
      { selector: 'node[?side]', style: { 'text-valign': 'center', 'text-halign': 'right', 'text-margin-x': 6, 'text-margin-y': 0, 'text-max-width': 150 } },
      { selector: 'node[cls="needs"]', style: { 'background-color': needs } },
      { selector: 'node[cls="needs"][why="decision"]', style: { 'border-width': 3, 'border-color': ink } },
      { selector: 'node[cls="working"]', style: { 'background-color': accent } },
      { selector: 'node[cls="closable"]', style: { 'background-color': free, 'opacity': 0.75 } },
      { selector: 'node[cls="quiet"]', style: { 'background-color': waits, 'opacity': 0.7 } },
      { selector: 'node[cls="gone"]', style: { 'background-color': surface, 'border-width': 2, 'border-color': waits, 'border-style': 'dashed' } },
      { selector: 'node[type="owner"]', style: { 'background-color': ink, 'color': ink, 'font-size': 13, 'font-weight': 700, 'shape': 'star' } },
      { selector: 'node[type="repo"], node[type="folder"]', style: { 'shape': 'round-rectangle', 'background-color': surface, 'border-width': 2, 'border-color': soft, 'width': 30, 'height': 22, 'color': soft } },
      { selector: 'node[type="folder"]', style: { 'border-style': 'dashed' } },
      { selector: 'node[type="machine"]', style: { 'shape': 'hexagon', 'background-color': surface, 'border-width': 2, 'border-color': soft, 'width': 28, 'height': 28 } },
      { selector: 'node[type="issue"], node[type="pr"]', style: { 'shape': 'diamond', 'background-color': surface, 'border-width': 2, 'border-color': unsure, 'width': 18, 'height': 18, 'font-size': 9, 'color': soft } },
      { selector: 'node[type="doc"]', style: { 'shape': 'rectangle', 'background-color': surface, 'border-width': 2, 'border-color': rule, 'width': 14, 'height': 18, 'font-size': 9, 'color': soft } },
      { selector: 'node[type="bundle"]', style: { 'shape': 'round-rectangle', 'background-color': surface, 'border-width': 1.5, 'border-style': 'dashed', 'border-color': soft, 'width': 'data(w)', 'height': 26, 'text-valign': 'center', 'text-halign': 'center', 'text-margin-x': 0, 'text-margin-y': 0, 'text-max-width': 460, 'color': soft, 'text-outline-width': 0 } },
      { selector: 'node[type="box"]', style: { 'compound-sizing-wrt-labels': 'exclude', 'shape': 'round-rectangle', 'background-color': surface, 'background-opacity': 0.6, 'border-width': 1.5, 'border-color': rule, 'padding': 14, 'text-valign': 'top', 'text-halign': 'center', 'text-margin-y': -4, 'color': soft, 'font-size': 12, 'text-max-width': 200 } },
      { selector: 'node[fs]', style: { 'font-size': 'data(fs)' } },
      { selector: 'node.off', style: { 'opacity': 0.14, 'text-opacity': 0 } },
      { selector: 'node:selected', style: { 'border-width': 4, 'border-color': accent, 'border-style': 'solid', 'opacity': 1, 'text-opacity': 1 } },
      { selector: 'edge', style: { 'width': 1.4, 'line-color': rule, 'curve-style': 'bezier', 'target-arrow-shape': 'none', 'target-arrow-color': rule, 'arrow-scale': 0.9, 'opacity': 0.9 } },
      { selector: 'edge[conf="observed"]', style: { 'line-style': 'dashed' } },
      { selector: 'edge[conf="inferred"]', style: { 'line-style': 'dotted', 'line-color': unsure, 'opacity': 0.75 } },
      { selector: 'edge[type="works_on"][conf="recorded"]', style: { 'line-style': 'solid', 'line-color': rule } },
      { selector: 'edge[type="waits_on_owner"]', style: { 'line-color': needs, 'target-arrow-color': needs, 'target-arrow-shape': 'triangle', 'width': 2 } },
      { selector: 'edge[type="told"]', style: { 'line-color': ink, 'target-arrow-color': ink, 'target-arrow-shape': 'triangle' } },
      { selector: 'edge[type="messaged"]', style: { 'line-color': accent, 'target-arrow-color': accent, 'target-arrow-shape': 'triangle', 'width': 2 } },
      { selector: 'edge[type="spawned"]', style: { 'line-color': soft, 'target-arrow-color': soft, 'target-arrow-shape': 'triangle' } },
      { selector: 'edge[?tree]', style: { 'curve-style': 'taxi', 'taxi-direction': 'rightward', 'taxi-turn': 22, 'taxi-turn-min-distance': 6 } },
      { selector: 'edge[type="mentions"]', style: { 'line-color': rule, 'width': 1 } },
      { selector: 'edge.off', style: { 'opacity': 0.1 } }
    ];
  }
  function elements(built) {
    var list = built.nodes.map(function (n) {
      var data = { id: n.id, label: n.label, type: n.type, size: n.size || 26 };
      ['cls', 'why', 'parent', 'side', 'of', 'lh', 'lv', 'w', 'two', 'dot', 'tight', 'tw', 'name', 'px', 'pw', 'ph'].forEach(function (k) { if (n[k]) data[k] = n[k]; });
      return n.type === 'box' ? { group: 'nodes', data: data } : { group: 'nodes', data: data, position: { x: n.x, y: n.y } };
    });
    var seen = new Set(built.nodes.map(function (n) { return n.id; })), dup = new Set();
    built.edges.forEach(function (e) {
      var id = e.type + ':' + e.s + '>' + e.t;
      if (dup.has(id) || !seen.has(e.s) || !seen.has(e.t)) return;
      dup.add(id);
      list.push({ group: 'edges', data: Object.assign({ id: id, source: e.s, target: e.t, type: e.type, conf: e.conf || 'observed' }, e.tree ? { tree: 1 } : {}) });
    });
    return list;
  }
  function drawMap() {
    if (!window.cytoscape) { $('map-empty').textContent = 'The map could not start in this browser. The inbox and the board hold the same sessions.'; $('map-empty').hidden = false; return; }
    bundles = {};
    $('cy').parentNode.style.height = '';
    var built = (BUILD[S.view] || viewAll)();
    var known = {}, again = Date.now() - drawnAt < 500; /* the marks may still be on their way: cytoscape moves none that is put back meanwhile, so they are put where they belong */
    if (cy) cy.nodes().forEach(function (n) { known[n.id()] = n.position(); });
    if (!cy) {
      cy = window.cytoscape({ container: $('cy'), style: style(), layout: { name: 'preset' }, minZoom: 0.15, maxZoom: 3, boxSelectionEnabled: false, autoungrabify: false });
      cy.on('viewport', function () { var at = cy.pan(), box = $('cy'); box.setAttribute('data-zoom', cy.zoom().toFixed(3)); box.setAttribute('data-pan', Math.round(at.x) + ',' + Math.round(at.y)); });
      var fitName = function (n) { /* 12 px on the screen and at most 240 wide, however far one has zoomed; beside the mark where the map's edge would cut it */
        var z = cy.zoom(), x = n.renderedPosition('x'), half = Math.min(240, 7.4 * n.data('label').length) / 2 + 6;
        n.data({ px: 12 / z, pw: 240 / z, ph: x < half ? 'right' : x > cy.width() - half ? 'left' : 'center' });
      };
      cy.on('mouseover mousemove', 'node[?dot]', function (ev) { if (!ev.target.hasClass('named')) { fitName(ev.target); ev.target.addClass('named'); } });
      cy.on('mouseout', 'node[?dot]', function (ev) { ev.target.removeClass('named'); });
      $('cy').addEventListener('mouseleave', function () { cy.nodes('.named').removeClass('named'); });
      cy.on('select drag', 'node[?dot]', function (ev) { fitName(ev.target); });
      cy.on('viewport', function () { cy.nodes('node[?dot]:selected, node[?dot].named').forEach(fitName); });
      cy.on('tap', function (ev) {
        if (ev.target !== cy) { if (ev.target.isNode() && ev.target.data('type') !== 'box') select(ev.target.id()); else if (ev.target.isNode() && ev.target.data('of')) select(ev.target.data('of')); return; }
        var near = hit(ev.renderedPosition.x, ev.renderedPosition.y);
        if (near) select(near); else closeSheet();
      });
    }
    lastTall = !WIDE.matches && !!built.tall;
    closest = WIDE.matches && built.closest || 1.15;
    var next = elements(built);
    cy.batch(function () {
      cy.elements().remove();
      cy.add(next);
    });
    if (lastTall && still()) { var full = across(); $('cy').parentNode.style.height = Math.max(280, Math.ceil(full.bb.h * full.z) + 2 * PAD) + 'px'; }
    gestures();
    if (!WIDE.matches) cy.nodes().panify();
    var rest = $('rest');
    rest.textContent = '';
    (built.rest || []).forEach(function (r) {
      var row = el('button', { type: 'button', class: 'restb', 'data-cls': r[2], 'aria-label': r[3], on: { click: function () { press(this); select(r[0]); } } }, [el('span', { class: 'dot ' + r[2] }), el('span', { text: r[1] })]);
      row.insertAdjacentHTML('beforeend', CHEVRON);
      rest.appendChild(row);
    });
    dim();
    $('map-empty').hidden = !built.empty;
    $('map-empty').textContent = built.empty || '';
    if (built.layout === 'cose') {
      cy.layout({ name: 'cose', animate: false, randomize: false, nodeRepulsion: function () { return 60000; }, idealEdgeLength: function () { return 90; }, gravity: 0.4, numIter: 1500, padding: 20, nodeDimensionsIncludeLabels: true }).run();
    } else {
      if (!lastTall && !again) cy.nodes().forEach(function (n) { var was = known[n.id()], to = n.position(); if (was && n.data('type') !== 'box' && (was.x !== to.x || was.y !== to.y)) { var goal = { x: to.x, y: to.y }; n.position(was); n.animate({ position: goal }, { duration: 320 }); } });
    }
    $('view-note').textContent = built.note || ''; /* before the fit: the line takes room from the map */
    $('view-note').hidden = !built.note;
    cy.resize();
    fit();
    if (S.sel && cy.getElementById(S.sel).length) cy.getElementById(S.sel).select();
    drawnAt = Date.now(); /* last: a slow device takes longer to draw than the marks take to move */
  }
  var PAD = 14, NAME = 12, NAME_MOST = 14; /* px: the room around the drawing; a group's name, and the most a fit may make of it (the sentence's size) */
  function across() { /* a drawing taller than the screen, fitted to the width */
    var bb = cy.elements().boundingBox();
    return { bb: bb, z: Math.min(1.15, ($('cy').clientWidth - 2 * PAD) / Math.max(bb.w, 1)) };
  }
  function whole() { /* all of it, in the middle, no larger than `closest` */
    var bb = cy.elements().boundingBox(), w = cy.width(), h = cy.height();
    var z = Math.min(closest, (w - 2 * PAD) / Math.max(bb.w, 1), (h - 2 * PAD) / Math.max(bb.h, 1));
    return { zoom: z, pan: { x: (w - bb.w * z) / 2 - bb.x1 * z, y: (h - bb.h * z) / 2 - bb.y1 * z } };
  }
  function fit(once) { /* `once`: no mark is moving */
    if (!cy) return;
    var box = $('cy');
    function settle() {
      cy.nodes('[?tight]').data('fs', Math.min(NAME, NAME_MOST / cy.zoom()));
      fitted = { z: cy.zoom(), x: cy.pan().x, y: cy.pan().y, w: box.clientWidth };
    }
    if (lastTall) { /* and read from its top */
      var at = across();
      cy.viewport({ zoom: at.z, pan: { x: (box.clientWidth - at.bb.w * at.z) / 2 - at.bb.x1 * at.z, y: PAD - at.bb.y1 * at.z } });
      settle();
      return;
    }
    cy.viewport(whole());
    settle();
    if (!once) setTimeout(function () { if (!lastTall) cy.animate(whole(), { duration: 200, complete: settle }); }, 360); /* the marks stand where they belong by now */
  }
  function asFitted() { var at = cy.pan(); return !!fitted && cy.zoom() === fitted.z && at.x === fitted.x && at.y === fitted.y; }

  /* ---------- rows: the same sessions as a list a thumb can read ---------- */
  function docketRow(n) {
    var d = n.data, c = cls(n), where = placeOf(n.id);
    return el('button', { class: 'row ' + c, type: 'button', on: { click: function () { select(n.id); } } }, [
      el('span', { class: 'row-say', text: rowAsk(n) || says(n) }),
      el('span', { class: 'row-meta' }, [el('time', { text: clock(d.said_at || d.since) }), el('b', { text: d.label }), where ? el('span', { class: 'row-place', text: label(where) }) : null, onMachine(d.machine)])]);
  }
  function listOf(title, nodes, open, cap) {
    if (!nodes.length) return null;
    var box = el('section', { class: 'reg' }, [el('h2', {}, [title, el('span', { class: 'count', text: String(nodes.length) })])]);
    nodes.slice(0, cap).forEach(function (n) { box.appendChild(docketRow(n)); });
    if (nodes.length > cap) {
      var more = el('details', { class: 'more' }, [el('summary', { text: (nodes.length - cap) + ' more' })]);
      nodes.slice(cap).forEach(function (n) { more.appendChild(docketRow(n)); });
      box.appendChild(more);
    }
    if (!open) { var fold = el('details', { class: 'fold' }, [el('summary', {}, [title, el('span', { class: 'count', text: String(nodes.length) })])]); Array.from(box.children).slice(1).forEach(function (c) { fold.appendChild(c); }); return fold; }
    return box;
  }
  /* ---------- labels: put an item out of view or keep it close; nothing is deleted ----------
     Every ask and every answer is an item of the owner's record, and may hold labels. A
     label is a path: archive/done belongs to the family archive, which hides its items
     from the lists (they stay under Archived, and come back when their session says
     something new); saved keeps an item close; anything else is a label of the owner's
     own. The families, their names and the gesture are the label component's
     (ZodalLabelledRows, inlined before this script); this section is what the page adds:
     where a label is kept, what a row's menu offers, and which rows a list shows.
     A label set here is kept in this browser at once and written to the owner's record
     (the console store's attention document, under ext.labels) when the page has one;
     the next snapshot of the page then carries it, on every device. */
  var LCFG = CFG.labels || null;
  var LOGIC = typeof ZodalLabelledRows === 'undefined' ? null : ZodalLabelledRows.logic;
  var ICON = { /* drawn with strokes, as the page's other icons; names are the label scheme's */
    'ellipsis': ['M12 11a1 1 0 1 0 0 2a1 1 0 0 0 0-2z', 'M5 11a1 1 0 1 0 0 2a1 1 0 0 0 0-2z', 'M19 11a1 1 0 1 0 0 2a1 1 0 0 0 0-2z'],
    'archive': ['M3 3h18a1 1 0 0 1 1 1v3a1 1 0 0 1-1 1H3a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1z', 'M4 8v11a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8', 'M10 12h4'],
    'bookmark': ['m19 21-7-4-7 4V5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2v16z'],
    'circle-check': ['M12 2a10 10 0 1 0 0 20a10 10 0 0 0 0-20z', 'm9 12 2 2 4-4'],
    'circle-x': ['M12 2a10 10 0 1 0 0 20a10 10 0 0 0 0-20z', 'm15 9-6 6', 'm9 9 6 6'],
    'library': ['m16 6 4 14', 'M12 6v14', 'M8 8v12', 'M4 4v16'],
    'bell-off': ['M10.268 21a2 2 0 0 0 3.464 0', 'M17 17H4a1 1 0 0 1-.74-1.673C4.59 13.956 6 12.499 6 8a6 6 0 0 1 .258-1.742', 'm2 2 20 20', 'M8.668 3.01A6 6 0 0 1 18 8c0 2.687.77 4.653 1.707 6.05'],
    'pin': ['M12 17v5', 'M9 10.76a2 2 0 0 1-1.11 1.79l-1.78.9A2 2 0 0 0 5 15.24V16a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1v-.76a2 2 0 0 0-1.11-1.79l-1.78-.9A2 2 0 0 1 15 10.76V7a1 1 0 0 1 1-1 2 2 0 0 0 0-4H8a2 2 0 0 0 0 4 1 1 0 0 1 1 1z'],
    'flag': ['M4 15s1-1 4-1 5 2 8 2 4-1 4-1V3s-1 1-4 1-5-2-8-2-4 1-4 1z', 'M4 22v-7'],
    'copy': ['M10 8h10a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H10a2 2 0 0 1-2-2V10a2 2 0 0 1 2-2z', 'M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2'],
    'copy-check': ['m12 15 2 2 4-4', 'M10 8h10a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H10a2 2 0 0 1-2-2V10a2 2 0 0 1 2-2z', 'M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2'],
    'link': ['M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71', 'M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71'],
    'external-link': ['M15 3h6v6', 'M10 14 21 3', 'M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6'],
    'trash': ['M3 6h18', 'M19 6v14c0 1-1 2-2 2H7c-1 0-2-1-2-2V6', 'M8 6V4c0-1 1-2 2-2h4c1 0 2 1 2 2v2'],
    'tag': ['M12.586 2.586A2 2 0 0 0 11.172 2H4a2 2 0 0 0-2 2v7.172a2 2 0 0 0 .586 1.414l8.704 8.704a2.426 2.426 0 0 0 3.42 0l6.58-6.58a2.426 2.426 0 0 0 0-3.42z', 'M7.5 7.5h.01'],
    'x': ['M18 6 6 18', 'M6 6l12 12'],
    'plus': ['M5 12h14', 'M12 5v14'],
    'archive-restore': ['M3 3h18a1 1 0 0 1 1 1v3a1 1 0 0 1-1 1H3a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1z', 'M4 8v11a2 2 0 0 0 2 2h2', 'M20 8v11a2 2 0 0 1-2 2h-2', 'm9 15 3-3 3 3', 'M12 12v9'],
    'bookmark-minus': ['m19 21-7-4-7 4V5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2v16z', 'M15 10H9'],
    'check': ['M20 6 9 17l-5-5']
  };
  function icon(name) { /* undefined for a name the page does not draw: the component then shows the words alone */
    return ICON[name] && drawn(ICON[name]);
  }
  function drawn(paths) {
    var NS = 'http://www.w3.org/2000/svg', svg = document.createElementNS(NS, 'svg');
    svg.setAttribute('class', 'i'); svg.setAttribute('viewBox', '0 0 24 24'); svg.setAttribute('aria-hidden', 'true');
    paths.forEach(function (d) { var path = document.createElementNS(NS, 'path'); path.setAttribute('d', d); svg.appendChild(path); });
    return svg;
  }
  function copyText(text) { /* resolves to whether the text is on the clipboard */
    if (navigator.clipboard && navigator.clipboard.writeText) return navigator.clipboard.writeText(text).then(function () { return true; }, function () { return oldCopy(text); });
    return Promise.resolve(oldCopy(text));
  }
  function oldCopy(text) { /* where the clipboard API is missing or refuses (an insecure origin, a frame without the permission) */
    var box = el('textarea', { readonly: '', 'aria-hidden': 'true', style: 'position:fixed;top:0;left:0;opacity:0' });
    box.value = text; document.body.appendChild(box); box.select();
    var ok = false;
    try { ok = document.execCommand('copy'); } catch (e) { ok = false; }
    box.remove();
    return ok;
  }
  function mkLabels() {
    var scheme = LCFG.scheme, MAX = LCFG.max || 12, GONE = 'deleted', PINNED = 'saved/pinned', COPIED = 'copied', KEY = 'crowsnest.labels.v1', KEEP_MS = 90 * 864e5;
    var hides = {};
    scheme.families.forEach(function (f) { if (f.hides) hides[f.id] = true; });
    function at(iso) { var v = Date.parse(iso || ''); return isNaN(v) ? 0 : v; }
    function away(l) { return !!hides[LOGIC.labelHead(l)] || l === GONE; } /* a label that takes its item out of the lists */

    /* What can be labelled: an item id of the owner's record -> the row it is, its revision and when it last spoke. */
    var info = {};
    Object.keys(LCFG.asks || {}).forEach(function (node) {
      var m = LCFG.asks[node], n = N.get(node);
      if (m && m.item && n) info[m.item] = { id: m.item, kind: 'ask', node: n, rev: m.rev || '', said: m.said || '', baked: m.at ? { ids: m.ids || [], rev: m.rev || '', at: m.at } : null };
    });
    (ANSWERS ? ANSWERS.rows : []).forEach(function (a) {
      if (a.id) info[a.id] = { id: a.id, kind: 'answer', row: a, rev: a.rev || '', said: a.answered || '', baked: a.labelled ? { ids: a.labels || [], rev: a.rev || '', at: a.labelled } : null };
    });

    /* Where a label set on this page waits until the snapshot carries it: this browser. One
       object, so keeping it elsewhere is a change in this one place. Another tab of the page
       writes the same key: what it wrote later is taken in before anything is written. */
    var mine = {};
    var local = (function () {
      var box = null;
      try { box = window.localStorage; box.getItem(KEY); } catch (e) { box = null; }
      function read() {
        var out = {};
        try {
          var v = JSON.parse((box && box.getItem(KEY)) || '{}');
          if (v && typeof v === 'object' && !Array.isArray(v)) Object.keys(v).forEach(function (item) {
            var e = v[item];
            if (e && Array.isArray(e.ids) && typeof e.at === 'string') out[item] = { ids: e.ids.filter(function (l) { return typeof l === 'string'; }), rev: String(e.rev || ''), at: e.at, sent: !!e.sent };
          });
        } catch (e) { /* unreadable: start over */ }
        return out;
      }
      function canon(all) { /* one spelling of the store, so equal contents are equal text */
        return JSON.stringify(Object.keys(all).sort().reduce(function (out, item) { var e = all[item]; out[item] = { ids: e.ids, rev: e.rev, at: e.at, sent: !!e.sent }; return out; }, {}));
      }
      function sync(dropped) { /* take in what was written elsewhere since, then write; answers the items that changed here */
        var theirs = read(), was = canon(theirs), taken = [];
        (dropped || []).forEach(function (item) { delete theirs[item]; delete mine[item]; });
        Object.keys(theirs).forEach(function (item) {
          var e = theirs[item], m = mine[item];
          if (!m || at(e.at) > at(m.at)) { mine[item] = e; taken.push(item); }
          else if (e.at === m.at && e.sent) m.sent = true; /* the same entry, sent from another tab */
        });
        /* Written only when it differs from what is there: two tabs that agree must not answer each other for ever. */
        var now = canon(mine);
        if (now !== was) { try { if (box) box.setItem(KEY, now); } catch (e) { /* a private window: the label holds until the page is closed */ } }
        return taken;
      }
      return { sync: sync };
    })();
    var db = null; /* the owner's record, through the page's store (the one the approvals use) */
    try { if (CFG.console && CFG.console.url && typeof cnHttpStore !== 'undefined' && /^https?:$/.test(location.protocol)) db = cnHttpStore.make(CFG.console.url).collection('attention'); } catch (e) { db = null; }
    local.sync();
    /* Forget what the snapshot has caught up with, and what was sent long ago. What was never sent is kept: it is the only copy. */
    local.sync(Object.keys(mine).filter(function (item) {
      var e = mine[item], known = info[item];
      return (known && known.baked && at(known.baked.at) >= at(e.at)) || ((e.sent || !db) && !known && Date.now() - at(e.at) > KEEP_MS);
    }));
    function held(item) { /* the newer of what the snapshot says and what was set here; a label that hides lapses once the item said something new */
      var known = info[item], e = mine[item] && (!known.baked || at(mine[item].at) > at(known.baked.at)) ? mine[item] : known.baked;
      if (!e) return [];
      var same = !e.rev || !known.rev || e.rev === known.rev, since = /T/.test(known.said) && at(known.said) > at(e.at);
      return same && !since ? e.ids.slice() : e.ids.filter(function (l) { return !away(l); });
    }

    /* Writing the record: read the item's document, set its labels, write it back whole, one at
       a time. A label set here just now is the later act, whatever another clock stamped; one
       that waited from an earlier visit gives way to what was set elsewhere since. */
    var sending = Promise.resolve(), failed = '', fresh = {}, FRESH_MS = 60000; /* how long "set just now" lasts: after it, a newer entry set elsewhere stands */
    var notice = el('p', { class: 'reg-note unsent', role: 'status', hidden: '' });
    function unsent() { return db ? Object.keys(mine).filter(function (item) { return !mine[item].sent; }) : []; }
    function tell() {
      var n = unsent().length;
      if (!n) failed = '';
      notice.textContent = '';
      notice.hidden = !(n && failed);
      if (notice.hidden) return;
      notice.appendChild(document.createTextNode((n === 1 ? '1 label is' : n + ' labels are') + ' kept on this device only: ' + (failed === 'signed-out' ? 'you are signed out. ' : failed === 'full' ? 'the record is full. ' : 'the record could not be reached. ')));
      notice.appendChild(failed === 'signed-out'
        ? el('button', { type: 'button', class: 'linkish', text: 'Sign in', on: { click: function () { signIn(); } } })
        : el('button', { type: 'button', class: 'linkish', text: 'Retry', on: { click: function () { this.textContent = 'Sending…'; flush(); } } }));
    }
    function send(item, entry) {
      var next = sending.catch(function () {}).then(function () {
        if (mine[item] !== entry || entry.sent) return null; /* a later change to the item took its place */
        var won = 'ours';
        return db.doc(item).change(function (snap) { /* asked again when another page wrote the document meanwhile */
          won = 'ours';
          var found = snap.exists ? snap.data() : null;
          /* No record of the item yet: the document made here says nothing of the owner's attention,
             so it is stamped older than any record and the first real one wins, labels and all. */
          found = found && typeof found === 'object' ? found : { id: item, updated_at: LCFG.no_record_at || '1970-01-01T00:00:00.000Z' };
          var ext = found.ext && typeof found.ext === 'object' ? found.ext : {}, theirs = ext.labels ? at(ext.labels.at) : 0;
          if (theirs >= at(entry.at)) {
            var same = theirs === at(entry.at) && Array.isArray(ext.labels.ids) && ext.labels.ids.join('\n') === entry.ids.join('\n');
            if (same) return null; /* it was written, and the answer was lost */
            var just = fresh[item] && fresh[item].entry === entry && Date.now() - fresh[item].made < FRESH_MS;
            if (!just) { won = { ids: ext.labels.ids, rev: ext.labels.rev, at: ext.labels.at }; return null; }
            entry.at = new Date(Math.max(Date.now(), theirs + 1)).toISOString();
          }
          var body = Object.assign({}, found, { id: item, ext: Object.assign({}, ext, { labels: { ids: entry.ids, rev: entry.rev, at: entry.at } }) });
          if (!body.updated_at) body.updated_at = LCFG.no_record_at || '1970-01-01T00:00:00.000Z';
          return body;
        }).then(function () { return won; });
      });
      sending = next;
      return next.then(function (won) {
        if (mine[item] !== entry) return;
        if (won === 'ours') { entry.sent = true; local.sync(); }
        else if (won && Array.isArray(won.ids)) { /* set elsewhere since: that one stands, and is shown */
          mine[item] = { ids: won.ids.filter(function (l) { return typeof l === 'string'; }), rev: String(won.rev || ''), at: String(won.at || ''), sent: true };
          local.sync();
          if (info[item]) { rows.setLabels(item, held(item)); redraw(); }
        }
        tell();
      }, function (err) { failed = err && err.code === 'signed-out' ? 'signed-out' : err && err.code === 'http-507' ? 'full' : 'offline'; tell(); });
    }
    function flush() { unsent().forEach(function (item) { send(item, mine[item]); }); }
    function keep(item, ids) { /* this browser first, so the label holds at once and with no network; then the record */
      /* After what it replaces and after what the session last said, whatever this device's clock reads. */
      var last = Math.max(at(mine[item] && mine[item].at), at(info[item].baked && info[item].baked.at), /T/.test(info[item].said) ? at(info[item].said) : 0);
      var entry = { ids: ids, rev: info[item].rev, at: new Date(Math.max(Date.now(), last + 1)).toISOString(), sent: false };
      mine[item] = entry;
      fresh[item] = { entry: entry, made: Date.now() };
      taken(local.sync());
      if (db) send(item, entry);
    }
    function taken(items) { /* labels another tab of this page set: shown here too */
      items = items.filter(function (item) { return info[item]; });
      items.forEach(function (item) { rows.setLabels(item, held(item)); });
      return items.length;
    }
    window.addEventListener('storage', function (ev) { if (ev.key === KEY && taken(local.sync())) redraw(); });
    window.addEventListener('online', flush);
    document.addEventListener('visibilitychange', function () { if (!document.hidden && failed) flush(); });

    var start = {};
    Object.keys(info).forEach(function (item) { start[item] = held(item); });
    function say(text) { ZodalLabelledRows.announcePolitely(text); }
    function redraw() { sentence(); if (S.lens === 'inbox') drawInbox(); else render(); }
    function placeOfRow(item) {
      var all = $('inbox').querySelectorAll('[data-labelled-id]');
      for (var i = 0; i < all.length; i++) if (all[i].getAttribute('data-labelled-id') === item) return i;
      return -1;
    }
    function refocus(was, item) { /* the row acted on, or the one that took its place: never the top of the page */
      var all = $('inbox').querySelectorAll('[data-labelled-id]'), same = $('inbox').querySelector('[data-labelled-id="' + item + '"]');
      if (was < 0 && !same) return;
      var to = same || all[Math.min(was, all.length - 1)], target = to && to.querySelector('button.row, summary');
      if (!target) { target = $('inbox').querySelector('h2'); if (target) target.setAttribute('tabindex', '-1'); } /* the last row left: stay in the list, where the keys are heard */
      if (target) target.focus({ preventScroll: true });
    }
    function shown(item) { return isView(S.box) ? inView(item, S.box) : !hidden(item); }
    var copies = {}; /* item -> what was copied of it on this visit, and when */
    function copied(item, what) { var when = copies[item] && copies[item][what]; return when ? 'Copied ' + clock(when) : undefined; }
    function copyOut(items, action, handle, back) { /* one block or one reference per item, in the order shown; each is marked as copied */
      var ref = action.id === 'copy-ref';
      copyText(items.map(ref ? reference : words).join(ref ? '\n\n' : '\n\n---\n\n')).then(function (ok) {
        var said = !ok ? 'Could not copy' : items.length === 1 ? 'Copied' : items.length + ' copied';
        handle.setText(said);
        say(said);
        if (ok) items.forEach(function (item) {
          (copies[item] = copies[item] || {})[action.id] = new Date().toISOString();
          if (rows.labelsOf(item).indexOf(COPIED) < 0 && rows.labelsOf(item).length < MAX) { rows.setLabels(item, rows.labelsOf(item).concat([COPIED])); keep(item, rows.labelsOf(item)); }
        });
        /* the menu shows the result where the finger is, then gives the list back with the rows marked */
        setTimeout(function () { if (ok) back(); else handle.setText(action.name); }, ok ? 700 : 2000);
      });
    }
    var rows = ZodalLabelledRows.createLabelledRows({
      scheme: scheme,
      labels: start,
      icons: icon,
      save: function (item, ids) { /* the record keeps so many labels on an item: one more is refused here, where it can be said */
        if (ids.length > MAX) return Promise.reject(new Error('an item holds at most ' + MAX + ' labels'));
        keep(item, ids);
      },
      onChange: function (c) { /* one item or several: one message and one Undo, which takes back exactly this change */
        var first = c.changes[0].id, was = placeOfRow(first);
        var left = c.changes.some(function (x) { return !shown(x.id); }), del = c.changes.some(function (x) { return x.change.added.indexOf(GONE) >= 0; });
        redraw();
        /* A row that stays shows its own new chip; one that left the list, or several at once, get the way back. */
        if (c.via !== 'undo' && (left || aloud || c.changes.length > 1) && window.UndoToast) window.UndoToast.offerUndo({ message: c.message, undo: function () { c.undo(); }, context: del ? 'remove-item' : 'move-to-trash' });
        if (c.via !== 'full-swipe') refocus(was, first);
      },
      rowActions: function (item) {
        var url = urlOf(item), ids = rows.labelsOf(item), out = [
          { id: 'copy-text', name: 'Copy text', hint: copied(item, 'copy-text'), icon: 'copy', keepOpen: true },
          { id: 'copy-ref', name: 'Copy reference', hint: copied(item, 'copy-ref') || 'Where an agent finds it', icon: 'link', keepOpen: true }];
        if (url) out.push({ id: 'open', name: 'Open the session', icon: 'external-link' });
        if (ids.indexOf(GONE) >= 0) out.push({ id: 'undelete', name: 'Restore', hint: 'Back to Archived', icon: 'archive-restore', placement: 'end' });
        else if (LOGIC.isHidden(scheme, ids)) out.push({ id: 'delete', name: 'Delete', hint: 'Off every list here until its session says something new. The session keeps it.', icon: 'trash', variant: 'destructive', placement: 'end' });
        return out;
      },
      onRowAction: function (item, action, handle) {
        if (action.id === 'open') { window.open(urlOf(item), '_blank', 'noopener,noreferrer'); return; }
        if (action.id === 'delete') { remove([item]); return; }
        if (action.id === 'undelete') { restore([item]); return; }
        copyOut([item], action, handle, function () { var was = placeOfRow(item); handle.close(); redraw(); refocus(was, item); });
      }
    });
    function urlOf(item) { var it = info[item], url = it.kind === 'ask' ? it.node.data.url : it.row.url; return /^https?:\/\//i.test(url || '') ? url : ''; }
    /* A row is named by what it says, so two asks of one session never share a name; the session is said under it. */
    function brief(text) { text = plain(text); return text.length > 80 ? text.slice(0, 77) + '...' : text; }
    function titleOf(item) { var it = info[item]; return brief(it.kind === 'ask' ? rowAsk(it.node) || CLASS_WORDS.needs : it.row.q); }
    function rowOf(item) { var it = info[item]; return { title: titleOf(item), subtitle: it.kind === 'ask' ? it.node.data.label : it.row.who }; }
    function words(item) { /* what the row says, whole, for pasting anywhere */
      var it = info[item], a = it.row;
      if (it.kind === 'ask') return it.node.data.label + ' asks: ' + (it.node.data.whole || plainAsk(it.node) || CLASS_WORDS.needs);
      return 'Q: ' + a.q + '\n\nA (' + a.who + (a.answered ? ', ' + a.answered : '') + '):\n' + (a.state === 'unanswered' ? 'No answer yet.' : a.a + (a.cut ? '\n[This is its beginning; the rest is in the session.]' : ''));
    }
    function reference(item) { /* enough for an agent to find it: what it is, the session, and the command that prints it whole */
      var it = info[item], a = it.row, d = it.node && it.node.data, short = function (text) { text = plain(text); return text.length > 160 ? text.slice(0, 157) + '...' : text; };
      var lines = [it.kind === 'ask'
        ? 'Ask from the Claude Code session "' + d.label + '"' + (d.said_at || d.since ? ' (' + (d.said_at || d.since) + ')' : '') + ': "' + short(plainAsk(it.node) || CLASS_WORDS.needs) + '"'
        : 'Answer from the Claude Code session "' + (a.by || a.who) + '"' + (a.answered ? ' (' + a.answered + ')' : '') + ' to the question: "' + short(a.q) + '"'];
      if (urlOf(item)) lines.push('Session: ' + urlOf(item));
      var on = it.kind === 'ask' ? d.machine : a.machine, away = on && on !== CFG.machine; /* the command reads the record of the machine it runs on */
      if (LCFG.reference) lines.push('Full text' + (away ? ', on ' + on : '') + ': ' + LCFG.reference + ' ' + item);
      return lines.join('\n');
    }
    /* Several at once go through the same door as one: one change, one message, one Undo (the key too). */
    function counted(items, word) { return items.length === 1 ? word : /^Label /.test(word) ? word + ' from ' + items.length : items.length + ' ' + word.toLowerCase(); }
    function remove(items) { rows.apply(items, GONE, { via: 'menu', message: counted(items, 'Deleted') }); } /* out of the archive too; its session still holds it, and it is listed under Deleted */
    function restore(items) { rows.remove(items, GONE, { via: 'menu', message: counted(items, 'Restored') }); }
    var hider = scheme.families.filter(function (f) { return f.hides; })[0];
    var aloud = false; /* the change being made has something to say beyond the row's own chip */
    function holds(item, label) { /* a family stands for each of its labels: what is Pinned is saved */
      var held = rows.labelsOf(item), family = LOGIC.familyOf(scheme, label);
      return family && family.id === label ? LOGIC.labelInFamily(held, label) !== undefined : held.indexOf(label) >= 0;
    }
    function change(items, label, add, said) { /* one label on or off several; answers why when none of them could change */
      var full = 0, moved = items.filter(function (item) {
        if (add && holds(item, label)) return false; /* "Save" on what is Pinned must not make it less */
        var c = (add ? LOGIC.applyLabel : LOGIC.removeLabel)(scheme, rows.labelsOf(item), label);
        if (!c.added.length && !c.removed.length) return false;
        if (add && c.after.length > MAX) { full += 1; return false; }
        return true;
      });
      var not = full ? full + ' not changed: an item holds at most ' + MAX + ' labels' : '';
      if (!moved.length) { say(not || 'Nothing to change'); return not || 'Nothing to change'; }
      aloud = !!not;
      rows[add ? 'apply' : 'remove'](moved, label, { via: 'menu', message: said(moved) + (not ? '. ' + not : '') });
      aloud = false;
      return '';
    }
    var menu = null; /* the open menu for several: it speaks of the items ticked when it opened, so it goes when the list is drawn again */
    function closeMenu() { if (menu) menu.close(); }
    function several(items, anchor, run) { /* the row's own menu, for several: a label is marked when all of them hold it */
      function all(label) { return items.every(function (item) { return holds(item, label); }); }
      var mine = PICK, families = scheme.families.map(function (f) { return f.id; });
      var shared = rows.labelsOf(items[0]).filter(function (l) { return l !== GONE && all(l); });
      families.forEach(function (id) { if (all(id) && LOGIC.labelInFamily(shared, id) === undefined) shared.push(id); }); /* one is Pinned, one is to follow up: both are saved */
      closeMenu();
      var sheet = ZodalLabelledRows.openLabelSheet({
        scheme: scheme, labels: shared, inUse: rows.inUse().filter(function (l) { return l !== GONE; }), icons: icon, anchor: anchor,
        title: items.length === 1 ? titleOf(items[0]) : items.length + ' selected',
        actions: [
          { id: 'copy-text', name: 'Copy text', icon: 'copy', keepOpen: true },
          { id: 'copy-ref', name: items.length === 1 ? 'Copy reference' : 'Copy references', hint: 'Where an agent finds ' + (items.length === 1 ? 'it' : 'them'), icon: 'link', keepOpen: true }],
        onClose: function () { menu = null; },
        onAction: function (action, handle) { copyOut(items, action, handle, function () { if (menu !== sheet || PICK !== mine) return; /* closed meanwhile: the selection goes on */ handle.close(); run(function () { redraw(); return ''; }); }); },
        onToggle: function (label) {
          var family = LOGIC.familyOf(scheme, label), whole = family && family.id === label, off = all(label);
          var word = off ? (whole && family.removedText) || 'Label removed' : family ? LOGIC.labelStatusText(scheme, label) : '';
          run(function () { return change(items, label, !off, function (moved) { return word ? counted(moved, word) : (moved.length === 1 ? 'Labelled ' : moved.length + ' labelled ') + LOGIC.describeLabel(scheme, label).name; }); });
        }
      });
      menu = sheet;
      if (items.length > 1) Array.prototype.forEach.call(sheet.element.querySelectorAll('[data-label]'), function (entry) { /* some hold it and some do not: said, not left to look like none */
        var label = entry.getAttribute('data-label'), n = items.filter(function (item) { return holds(item, label); }).length;
        if (!n || n === items.length) return;
        entry.setAttribute('aria-pressed', 'mixed');
        var text = entry.querySelector('.zodal-sheet-text'), hint = text && text.querySelector('.zodal-sheet-hint');
        if (!text) return;
        if (!hint) { hint = el('span', { class: 'zodal-sheet-hint' }); text.appendChild(hint); }
        hint.textContent = n + ' of ' + items.length + (n === 1 ? ' has it' : ' have it');
      });
    }
    var keeper = scheme.families.filter(function (f) { return !f.hides; })[0];
    function put(items, away) { /* what the two keys and the two swipes do, for several: out of the lists, or kept close, and back when all of them are, as on one row */
      var family = away ? hider : keeper;
      if (family && items.every(function (item) { return holds(item, family.id); })) return change(items, family.id, false, function (moved) { return counted(moved, family.removedText || 'Label removed'); });
      return family ? change(items, family.id, true, function (moved) { return counted(moved, family.appliedText || family.name); }) : 'Nothing to change';
    }
    function batch(view) { /* what a selection in this view can do: out of the view, and into or out of the archive */
      var family = LOGIC.familyOf(scheme, view), out = [];
      function off(id, name, word) { return { id: id, name: name, run: function (items) { rows.remove(items, view, { via: 'menu', message: counted(items, word) }); } }; }
      var archive = hider && { id: 'archive', name: hider.verb || hider.name, run: function (items) { return put(items, true); } };
      if (!isView(view)) return archive ? [archive] : []; /* a lane of the inbox: the rest is under More, so that Cancel stays on a phone's bar */
      if (view === GONE) out.push({ id: 'restore', name: 'Restore', run: restore });
      else if (family && family.hides) out.push(off('restore', family.undoVerb || 'Restore', family.removedText || 'Restored'), { id: 'delete', name: 'Delete', run: remove });
      else if (family) out.push(off('remove', family.undoVerb || 'Remove', family.removedText || 'Removed'));
      else out.push(off('remove', 'Remove label', 'Label removed'));
      if (archive && !(family && family.hides) && view !== GONE) out.push(archive);
      return out;
    }
    function gone(item) { return rows.labelsOf(item).indexOf(GONE) >= 0; }
    function hidden(item) { return !!info[item] && (gone(item) || LOGIC.isHidden(scheme, rows.labelsOf(item))); }
    function inView(item, view) { return !!info[item] && (view === GONE ? gone(item) : !gone(item) && LOGIC.inLabelView(scheme, rows.labelsOf(item), view)); }
    function isView(box) { return ['all', 'asks', 'answers'].indexOf(box) < 0; }
    function count(view) { return Object.keys(info).filter(function (item) { return inView(item, view); }).length; }
    function views() { /* what the inbox can be narrowed to beyond its two lanes: each family in use, then each label of the owner's own */
      var out = [], free = [];
      scheme.families.slice().sort(function (a, b) { return (a.hides ? 1 : 0) - (b.hides ? 1 : 0); }).forEach(function (f) { out.push([f.id, f.appliedText || f.name]); });
      Object.keys(info).forEach(function (item) {
        if (gone(item)) return;
        rows.labelsOf(item).forEach(function (l) { if (!LOGIC.familyOf(scheme, l) && free.indexOf(l) < 0) free.push(l); });
      });
      free.sort().forEach(function (l) { out.push([l, LOGIC.describeLabel(scheme, l).name]); });
      if (S.box === GONE) out.push([GONE, 'Deleted']); /* reached from the end of the archive, never a chip of its own otherwise */
      return out.map(function (v) { return [v[0], v[1], count(v[0])]; }).filter(function (v) { return v[2] > 0 || (v[0] === S.box && v[0] !== GONE) || (hides[v[0]] && count(GONE) > 0); }); /* the archive is the way to what was deleted */
    }
    function wrap(item, content, kind, still) { /* the row as a card that swipes, with its menu and its labels; `still` while the list is being ticked */
      var chips = rows.chips(item);
      if (chips) (content.querySelector('.row-meta') || content).appendChild(chips);
      Array.prototype.forEach.call(content.querySelectorAll('pre, .ans-line'), function (wide) { wide.setAttribute('data-no-swipe', ''); }); /* these scroll sideways themselves */
      var box = still ? content : rows.wrapRow(item, content, rowOf(item));
      var menu = still ? null : box.querySelector('.zodal-row-more');
      if (menu) { /* with a mouse: a tick box beside the menu while the pointer is on the card */
        menu.title = 'Labels and actions (L)';
        menu.parentNode.insertBefore(el('button', { type: 'button', class: 'pick-start', tabindex: '-1', title: 'Select (X)', 'aria-label': 'Select ' + titleOf(item), on: { click: function () { startPick(item); } } }), menu);
      }
      box.classList.add('item', 'item-' + kind);
      if (hidden(item)) box.classList.add('item-away'); /* put away: it no longer says "waits on you" */
      return box;
    }
    rows.bindKeys($('inbox'), function (target) { var row = target.closest('[data-labelled-id]'); return row ? row.getAttribute('data-labelled-id') : null; }, rowOf);
    if (window.UndoToast) window.UndoToast.mountUndoToast();
    if (db) flush(); /* what an earlier visit could not send */
    return {
      rows: rows, has: function (item) { return !!info[item]; }, itemOf: function (n) { var m = (LCFG.asks || {})[n.id]; return m && info[m.item] ? m.item : ''; },
      hidden: hidden, inView: inView, isView: isView, views: views, wrap: wrap, batch: batch, put: put, several: several, closeMenu: closeMenu, titleOf: titleOf, notice: notice, count: count, GONE: GONE,
      holds: function (view) { var f = LOGIC.familyOf(scheme, view); return !!(f && f.hides && f.id === view); },
      pinned: function (item) { return !!info[item] && rows.labelsOf(item).indexOf(PINNED) >= 0; },
      items: function (view) { return Object.keys(info).filter(function (item) { return inView(item, view); }).map(function (item) { return info[item]; }); },
      name: function (view) { if (view === GONE) return 'Deleted'; var f = LOGIC.familyOf(scheme, view); return f && f.id === view ? (f.appliedText || f.name) : LOGIC.describeLabel(scheme, view).name; },
      note: function (view) {
        if (view === GONE) return 'Off every list. Their sessions still hold them; one comes back when its session says something new.';
        var f = LOGIC.familyOf(scheme, view);
        return f && f.hides ? 'Out of the inbox, kept. An item comes back when its session says something new.' : '';
      }
    };
  }
  var LAB = null;
  try { LAB = LCFG && LOGIC ? mkLabels() : null; } catch (e) { LAB = null; /* the inbox still lists everything, without labels */ }
  /* A row of the inbox as a card: one that can be labelled when the owner's record knows the item. */
  var PICK = null; /* while a label view is being ticked: { view, ids: { item: true } } */
  function item(id, content, kind) {
    if (LAB && LAB.has(id)) return LAB.wrap(id, content, kind, !!PICK);
    content.classList.add('item', 'item-' + kind);
    return content;
  }
  function askItem(n) { return LAB ? LAB.itemOf(n) : ''; }
  function pinnedFirst(list, idOf) { /* what is pinned stays at the top, in the order it had */
    if (!LAB) return list;
    return list.filter(function (x) { return LAB.pinned(idOf(x)); }).concat(list.filter(function (x) { return !LAB.pinned(idOf(x)); }));
  }
  function unreadAnswers() { /* the lane: not read yet and not put away, and what is pinned whether read or not */
    if (!ANSWERS) return [];
    var list = ANSWERS.rows.filter(function (a) { return LAB ? !LAB.hidden(a.id) && (!a.read || LAB.pinned(a.id)) : !a.read; });
    return pinnedFirst(list, function (a) { return a.id; });
  }
  function unreadCount() { /* the snapshot's count, corrected by what was put away or brought back on this page since */
    if (!ANSWERS) return 0;
    var was = ANSWERS.rows.filter(function (a) { return !a.read && !((a.labels || []).some(function (l) { return l === 'deleted' || (LCFG && LCFG.scheme.families.some(function (f) { return f.hides && f.id === l.split('/')[0]; })); })); }).length;
    var now = ANSWERS.rows.filter(function (a) { return !a.read && !(LAB && LAB.hidden(a.id)); }).length;
    return Math.max(0, ANSWERS.unread - was + now);
  }

  /* ---------- the inbox: what waits on the owner, and nothing else first ----------
     Two lanes. Asks: a session cannot go on until its person answers. Answers: what the
     sessions said to the person's own questions, the ones not read yet. One count per
     lane, on the chip that filters to it; the same numbers the lists hold. */
  var KIND = { decision: 'Decide', action: 'Errand', question: 'Question' };
  function asks() {
    var rank = { decision: 0, action: 1 };
    var list = BY_CLASS.needs.filter(function (n) { return !(LAB && LAB.hidden(askItem(n))); }).sort(function (a, b) { var x = rank[a.data.why], y = rank[b.data.why]; return ((x === undefined ? 2 : x) - (y === undefined ? 2 : y)) || byInterest(a, b); });
    return pinnedFirst(list, askItem);
  }
  /* What is new since the owner last looked. This browser keeps which asks the Inbox has
     shown (ids, revisions and machines, never a word of one): an ask counts as seen once its
     row was drawn on a page in sight, not because the page was opened. A visit lasts half an
     hour from its start, so a reload does not make "new" go away before it was read. */
  var LOOKED = (function () {
    var KEY = 'crowsnest.looked.v1:' + location.pathname, VISIT = 30 * 6e4, mine = AS_OF.getTime() || 0;
    var box = null, visit = null, shown = null, marks = {}; /* marks: every ask of this page, put away or not -> what it says (rev; for a prompt also since when: the same words again are a new ask) and on which machine */
    BY_CLASS.needs.forEach(function (n) {
      var m = ((LCFG && LCFG.asks) || {})[n.id] || {}, d = n.data;
      marks[n.id] = {
        rev: String(m.rev || d.said_at || '') + (d.status === 'waiting' && d.since ? '@' + d.since : ''),
        on: m.on ? m.on : d.machine && d.machine !== CFG.machine ? d.machine : (CFG.copied_asks || []).indexOf(n.id) >= 0 ? '?' : ''
      };
    });
    try { box = window.localStorage; } catch (e) { box = null; }
    function plain(v) { return !!v && typeof v === 'object' && !Array.isArray(v); }
    function has(all, id) { return Object.prototype.hasOwnProperty.call(all, id); }
    function past(v) { return typeof v === 'number' && v > 0 && v <= Date.now(); }
    function kept(all) { /* the entries of a stored list that are entries */
      var out = {};
      Object.keys(plain(all) ? all : {}).forEach(function (id) { if (plain(all[id])) out[id] = all[id]; });
      return out;
    }
    function read() {
      var v = null;
      try { v = JSON.parse(box.getItem(KEY) || 'null'); } catch (e) { v = null; }
      return plain(v) && plain(v.seen) && past(v.at) && past(v.began) ? v : null;
    }
    function heard(on) { /* whether what is missing from that machine is gone: not while its file is late or cannot be read, nor for a synced copy, which leaves when its push is old */
      return !on || MACHINES.some(function (m) { return m.name === on && !m.error && Math.abs(AS_OF - new Date(m.as_of)) < m.late_after * 6e4; });
    }
    function away(id) { return has(marks, id) && !!(LAB && LAB.hidden(askItem(N.get(id)))); }
    function older(was) { return !!was && past(was.of) && was.of > mine; } /* a newer copy of the page was looked at, in another tab: this one has nothing to say */
    function over(was) { return Date.now() - was.began >= VISIT; }
    function begin() { /* which visit this is, by what was kept */
      var was = read();
      if (older(was)) visit = { began: 0, since: 0, base: null, seen: {} };
      else if (!was) visit = { began: Date.now(), since: 0, base: null, seen: Object.assign({}, marks) }; /* the first: all that is here is where it starts from */
      else if (over(was)) visit = { began: Date.now(), since: was.at, base: kept(was.seen), seen: kept(was.seen) };
      else visit = { began: was.began, since: past(was.since) ? was.since : 0, base: past(was.since) && plain(was.base) ? kept(was.base) : null, seen: kept(was.seen) };
      /* put away when it was last here, and back: its session said something, so it is new */
      Object.keys(visit.base || {}).forEach(function (id) { if (visit.base[id].away && has(marks, id) && !away(id)) delete visit.base[id]; });
    }
    function keep() { /* what was drawn is seen, once the page is in sight */
      if (!visit || document.hidden) return;
      var was = read(), seen = visit.seen;
      if (older(was)) return;
      var later = was && was.began > visit.began; /* another tab began a visit since: that one stands */
      if (was) Object.keys(kept(was.seen)).forEach(function (id) { if (!has(seen, id)) seen[id] = was.seen[id]; }); /* seen in another tab */
      (shown || []).forEach(function (id) { seen[id] = marks[id]; });
      Object.keys(seen).forEach(function (id) { if (!has(marks, id) && heard(seen[id].on)) delete seen[id]; });
      [seen, visit.base || {}].forEach(function (all) {
        Object.keys(all).forEach(function (id) { if (has(marks, id)) all[id] = Object.assign({}, all[id], { away: away(id) }); });
      });
      var to = later ? was : visit;
      try { if (box) box.setItem(KEY, JSON.stringify({ at: shown || !was ? Date.now() : was.at, began: to.began, of: mine, seen: seen, base: to.base, since: to.since })); } catch (e) { /* a private window: nothing is kept, so nothing reads as new */ }
    }
    function isNew(n) { return !!visit && !!visit.base && has(marks, n.id) && !away(n.id) && (!has(visit.base, n.id) || visit.base[n.id].rev !== marks[n.id].rev); }
    function line() { /* "2 new, 1 cleared since 09:12"; '' on a first visit or when nothing moved */
      if (!visit || !visit.base) return '';
      var made = asks().filter(isNew).length;
      var gone = Object.keys(visit.base).filter(function (id) { return !has(marks, id) && !visit.base[id].away && heard(visit.base[id].on); }).length;
      var said = [made ? made + ' new' : '', gone ? gone + ' cleared' : ''].filter(Boolean).join(', ');
      return said ? said + ' since ' + clock(new Date(visit.since).toISOString()) : '';
    }
    function tell(node) { /* a mark or a line of the list, by what is so now: written in place, so nothing that is open closes */
      var id = node.getAttribute('data-new'), said = id ? '' : line();
      node.hidden = id ? !isNew(N.get(id)) : !said;
      if (!id) node.textContent = node.getAttribute('data-moved') + said;
      return node;
    }
    document.addEventListener('visibilitychange', function () { /* back in sight; after a while it is another visit */
      if (!visit || document.hidden) return;
      var was = read(), next = !was || over(was) || was.began !== visit.began;
      if (S.lens !== 'inbox' || !$('asks')) { if (next) visit = null; return; } /* it begins when the asks are next drawn */
      if (next) begin();
      keep();
      document.querySelectorAll('[data-new],[data-moved]').forEach(tell);
    });
    return {
      drew: function (list) { /* the asks about to be drawn; null for another list */
        if (!visit) begin();
        shown = list && list.map(function (n) { return n.id; });
        keep();
      },
      mark: function (n) { return tell(el('span', { class: 'row-new', 'data-new': n.id, text: 'New' })); },
      moved: function (before) { return tell(el('span', { class: 'moved', 'data-moved': before })); }
    };
  })();
  function askRow(n) {
    var d = n.data, where = placeOf(n.id);
    return item(askItem(n), el('button', { class: 'row ask', type: 'button', on: { click: function () { select(n.id); } } }, [
      el('span', { class: 'row-kind' }, [el('b', { text: cls(n) === 'needs' ? (KIND[d.why] || KIND.question) : says(n) }), LOOKED.mark(n), el('time', { text: clock(d.said_at || d.since) })]),
      el('span', { class: 'row-say', text: rowAsk(n) || CLASS_WORDS.needs }),
      el('span', { class: 'row-meta' }, [el('b', { text: d.label }), where ? el('span', { class: 'row-place', text: label(where) }) : null, onMachine(d.machine)])]), cls(n) === 'needs' ? 'ask' : 'session');
  }
  var INLINE = /\*\*([^*\n]+)\*\*|`([^`\n]+)`|\[([^\]\n]{1,300})\]\(((?:x-safari-)?https?:\/\/[^\s)\\]{1,2000})\)|((?:x-safari-)?https?:\/\/[^\s\\<>"')\]]+[^\s\\<>"')\].,;:!?])/g;
  var IOS = /iP(hone|ad|od)/.test(navigator.userAgent) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1); /* an iPad says it is a Mac */
  function goesTo(url) { return IOS ? url : url.replace(/^x-safari-/i, ''); } /* "open this in Safari" is a scheme only a phone or an iPad knows */
  function inline(text, into) { /* bold, code, links: built as nodes, never as markup */
    var last = 0, m;
    INLINE.lastIndex = 0;
    while ((m = INLINE.exec(text))) {
      into.appendChild(linked(text.slice(last, m.index)));
      if (m[1]) { into.appendChild(inline(m[1], el('b'))); INLINE.lastIndex = m.index + m[0].length; } /* a link in bold is a link */
      else if (m[2]) into.appendChild(el('code', { text: m[2] }));
      else {
        /* a link a session wrote: its words, and beside them where it really goes, so a label cannot pass for another address */
        into.appendChild(el('a', { href: goesTo(m[4] || m[5]), target: '_blank', rel: 'noopener noreferrer', text: m[3] || m[5] }));
        if (m[3] && !names(m[3], host(m[4]))) into.appendChild(el('span', { class: 'goes', text: ' (' + host(m[4]) + ')' }));
      }
      last = m.index + m[0].length;
    }
    into.appendChild(linked(text.slice(last)));
    return into;
  }
  function host(url) { try { return new URL(url.replace(/^x-safari-/i, '')).host; } catch (e) { return ''; } } /* of the address the link opens */
  function names(label, where) { return !!where && (' ' + label.toLowerCase() + ' ').split(/[^a-z0-9.:-]+/).indexOf(where) >= 0; } /* the whole host, not a part of another one */
  function plain(text) { /* the same words on one line, for a row that shows only their start */
    return String(text).replace(/\*\*([^*\n]+)\*\*/g, '$1').replace(/`([^`\n]+)`/g, '$1').replace(/\[([^\]\n]{1,300})\]\((?:x-safari-)?https?:\/\/[^\s)]{1,2000}\)/g, '$1').replace(/^\s*#+\s+/gm, '').replace(/\s+/g, ' ').trim();
  }
  function prose(text) { /* paragraphs, list items and headings, as the session wrote them */
    var box = el('div', { class: 'ans-full' }), fence = null;
    String(text).split(/\n\s*\n/).forEach(function (para) {
      var p = null;
      if (fence) fence.appendChild(document.createTextNode('\n'));
      para.split('\n').forEach(function (line) {
        if (/^\s*```/.test(line)) { if (fence) fence = null; else { fence = el('pre'); box.appendChild(fence); } p = null; return; }
        if (fence) { fence.appendChild(document.createTextNode(line + '\n')); return; } /* code, as written: never joined into one line */
        if (/^\s*\|/.test(line)) { p = null; box.appendChild(el('p', { class: 'ans-line', text: line.trim() })); return; }
        var item = /^\s*(?:[-*•]|\d+[.)])\s+/.exec(line), head = /^\s*#+\s+(.*)$/.exec(line);
        if (!line.trim()) return;
        if (item || head) { p = null; box.appendChild(inline(head ? head[1] : line.trim(), el('p', { class: head ? 'ans-head' : 'ans-item' }))); return; }
        if (!p) { p = el('p'); box.appendChild(p); } else p.appendChild(document.createTextNode(' '));
        inline(line.trim(), p);
      });
    });
    return box;
  }
  function answerRow(a) {
    /* said on the row only when the answer is not simply the session's own: in part, or given by another session */
    var how = a.state === 'partly' ? 'answered in part' : (a.by && a.by !== a.who ? 'answered by ' + a.by : '');
    var where = a.node && N.get(a.node) ? placeOf(a.node) : '', said = a.state === 'unanswered' ? 'No answer yet.' : plain(a.gist || a.a);
    var turn = el('span', { class: 'turn' });
    turn.insertAdjacentHTML('beforeend', CHEVRON);
    var row = el('details', { class: 'ans' + (a.state === 'unanswered' ? ' none' : ''), 'data-at': ANSWERS ? String(ANSWERS.rows.indexOf(a)) : null }, [el('summary', {}, [el('span', { class: 'ans-text' }, [
      el('span', { class: 'ans-q' }, [turn, el('b', { text: 'You asked: ' }), plain(a.q)]),
      el('span', { class: 'ans-a', text: said }),
      el('span', { class: 'row-meta' }, [el('b', { text: a.who }), where ? el('span', { class: 'row-place', text: label(where) }) : null, onMachine(a.machine), el('time', { text: clock(a.answered || a.asked) }), how ? el('span', { text: how }) : null])])])]);
    row.appendChild(a.state === 'unanswered' ? el('div', { class: 'ans-full' }, [el('p', { text: 'No session has answered this yet.' })]) : prose(a.a));
    var links = el('p', { class: 'ans-links' });
    if (a.cut) links.appendChild(el('span', { text: 'This is its beginning; the rest is in the session.' }));
    if (/^https?:\/\//i.test(a.url || '')) { links.appendChild(el('a', { href: a.url, target: '_blank', rel: 'noopener noreferrer', text: a.by && a.by !== a.who ? 'Open the session that answered' : 'Open the session' })); links.lastChild.insertAdjacentHTML('beforeend', EXTERNAL); }
    if (links.childNodes.length) row.appendChild(links);
    return item(a.id, row, 'answer');
  }
  function more(text, box) {
    var b = el('button', { class: 'to-all', type: 'button', text: text, on: { click: function () { press(this); S.box = box; writeHash(placeOfBox(box)); render(); window.scrollTo(0, 0); } } });
    b.insertAdjacentHTML('beforeend', CHEVRON);
    return b;
  }
  function showRest(text, lane) { /* the way on while a list is ticked: the rest of the lane joins it here, and the ticks stay */
    return el('button', { class: 'to-all', type: 'button', 'data-rest': lane, text: text, on: { click: function () {
      var at = $(lane).querySelectorAll('input[data-pick]').length;
      PICK.whole[lane] = true;
      drawInbox();
      var next = $(lane).querySelectorAll('input[data-pick]')[at];
      if (next) next.focus({ preventScroll: true });
    } } });
  }
  function placeOfBox(box) { return !!(LAB && LAB.isView(box)); } /* a label's own list, as against a lane of the inbox */
  function head(title, count, word) { return el('h2', {}, [title, el('span', { class: 'count', text: count + (word ? ' ' + word : '') })]); }
  function quietMachines() { /* one line per machine not heard from in time, or whose inbox could not be read: its rows stay, and say how old they are */
    var said = MACHINES.map(function (m) {
      var who = m.name || 'The other machines';
      if (m.error) return who + ': ' + m.error + ', so what waits on you there is not here.'; /* no name: the folder, or the files past the cap */
      var mins = (new Date() - new Date(m.as_of)) / 60000;
      if (mins <= -m.late_after) return who + ' has a clock that is ahead: what it shows here may be older than it says.';
      return mins >= m.late_after ? who + ' was last heard from ' + age(m.as_of) + ': what it shows here is from then.' : '';
    }).filter(Boolean);
    if (!said.length) return null;
    return el('div', { class: 'late', id: 'late', role: 'note' }, said.map(function (text) { return el('p', { text: text }); }));
  }
  function asksLane(list, cap, pick) {
    LOOKED.drew(list.slice(0, cap));
    var box = el('section', { class: 'reg lane', id: 'asks' }, [list.length ? pick.head(head('Asks', list.length)) : head('Asks', 0)]);
    if (!list.length) { box.appendChild(el('p', { class: 'calm', text: 'No session waits on you' })); box.lastChild.appendChild(LOOKED.moved(': ')); box.lastChild.appendChild(document.createTextNode('.')); return box; }
    var why = { decision: 0, action: 0, question: 0 };
    list.forEach(function (n) { why[n.data.why in why ? n.data.why : 'question'] += 1; });
    box.appendChild(el('p', { class: 'reg-note', text: [[why.decision, 'decision', 'decisions'], [why.action, 'errand', 'errands'], [why.question, 'question', 'questions']].filter(function (p) { return p[0]; }).map(function (p) { return p[0] + ' ' + (p[0] === 1 ? p[1] : p[2]); }).join(' · ') }));
    box.lastChild.appendChild(LOOKED.moved(' · '));
    list.slice(0, cap).forEach(function (n) { box.appendChild(pick.card(askItem(n), askRow(n))); });
    if (list.length > cap) box.appendChild((PICK ? showRest : more)((list.length - cap) + ' more ' + (list.length - cap === 1 ? 'ask' : 'asks'), 'asks'));
    return box;
  }
  function dayOf(iso) { /* which of the list's three ages an answer has: 0 today, 1 this week, 2 older */
    var t = new Date(iso);
    if (isNaN(t)) return 2;
    var days = Math.round((new Date(AS_OF.getFullYear(), AS_OF.getMonth(), AS_OF.getDate()) - new Date(t.getFullYear(), t.getMonth(), t.getDate())) / 864e5);
    return days <= 0 ? 0 : days < 7 ? 1 : 2;
  }
  function answersLane(list, cap, grouped, pick) {
    var unread = unreadCount(), box = el('section', { class: 'reg lane', id: 'answers' }, [list.length ? pick.head(head('Answers', unread, 'unread')) : head('Answers', unread, 'unread')]);
    if (!list.length && unread <= 0) box.appendChild(el('p', { class: 'calm', text: 'No unread answers.' }));
    var last = -1;
    list.slice(0, cap).forEach(function (a) {
      var day = dayOf(a.answered || a.asked);
      if (grouped && day !== last) { box.appendChild(el('h3', { text: ['Today', 'This week', 'Older'][day] })); last = day; }
      box.appendChild(pick.card(a.id, answerRow(a)));
    });
    if (PICK) { /* only what can be ticked, until the selection ends */
      if (list.length > cap) box.appendChild(showRest((list.length - cap) + ' more ' + (list.length - cap === 1 ? 'answer' : 'answers'), 'answers'));
      return box;
    }
    /* the page carries the newest ones; the count is of all of them, and it says where the others are */
    var older = unread - list.filter(function (a) { return !a.read; }).length, oldest = list.length ? list[list.length - 1] : null, here = list.length - cap;
    if (here > 0) box.appendChild(more(here + ' more ' + (here === 1 ? 'answer' : 'answers') + (older > 0 ? ' on this page' : ''), 'answers'));
    var on = ANSWERS.elsewhere || {}, where = Object.keys(on).map(function (name) { return on[name] + ' on ' + name; }).join(', ');
    if (older > 0) box.appendChild(el('p', { class: 'reg-note', text: older + (oldest ? ' older' : '') + ' unread ' + (older === 1 ? 'answer is' : 'answers are') + ' not on this page' + (oldest ? ' (from before ' + clock(oldest.answered || oldest.asked) + ')' : '') + (where ? ': ' + where : '') + '.' }));
    if (here <= 0 && CFG.questions_href) {
      var all = el('a', { class: 'to-all', href: CFG.questions_href, target: '_top', text: 'Everything you asked' + (ANSWERS.asked ? ' (' + ANSWERS.asked + ')' : '') });
      all.insertAdjacentHTML('beforeend', CHEVRON);
      box.appendChild(all);
    }
    return box;
  }
  /* Several at once: what a list shows is ticked, then one action takes them all, with one
     Undo. `found` is what can be ticked, in the order shown: the bar's All means these. */
  var KEYS = LAB ? ZodalLabelledRows.DEFAULT_LABELLED_KEYS : {};
  function pickList(view, found) {
    var acts = LAB.batch(view), can = found.length > 0 && acts.length > 0, offered = false, ticks = [], runs = [], count = null, all = null;
    if (PICK && (PICK.view !== view || !can)) PICK = null;
    function ticked() { return found.filter(function (id) { return PICK.ids[id]; }); }
    function tell() {
      if (!PICK) return;
      var n = ticked().length;
      count.textContent = '';
      count.appendChild(document.createTextNode(n));
      count.appendChild(el('span', { class: 'pick-word', text: ' selected' }));
      note(''); bar.classList.remove('asks');
      all.textContent = n === found.length ? 'None' : 'All';
      runs.forEach(function (b) { b.setAttribute('aria-disabled', String(!n)); });
    }
    function note(text) { var line = $('pick-note'); line.textContent = text; line.hidden = !text; }
    function some() { var items = ticked(); if (!items.length) count.textContent = 'Tick items first'; bar.classList.toggle('asks', !items.length); return items; }
    function after() { /* the list is drawn again: stay by it */
      var to = $('pick-on') || $('inbox').querySelector('h2');
      if (!to) return;
      if (to.tagName === 'H2' && !to.hasAttribute('tabindex')) to.setAttribute('tabindex', '-1');
      to.focus({ preventScroll: true });
    }
    function run(change) { /* leave the selection, make the change; when nothing could change, say why and keep the ticks */
      var was = PICK;
      PICK = null;
      var why = change();
      if (why) { PICK = was; note(why); } else after();
    }
    if (PICK) {
      count = el('span', { class: 'pick-count', role: 'status' });
      all = el('button', { type: 'button', class: 'tool', id: 'pick-all', on: { click: function () {
        var on = ticked().length !== found.length;
        found.forEach(function (id) { if (on) PICK.ids[id] = true; else delete PICK.ids[id]; });
        ticks.forEach(function (tick) { tick.checked = on; });
        tell();
      } } });
      runs = acts.map(function (act) {
        return el('button', { type: 'button', class: 'tool', 'data-batch': act.id, on: { click: function () { var items = some(); if (!items.length) return; press(this); run(function () { return act.run(items); }); } } }, [act.name]);
      });
      runs.push(el('button', { type: 'button', class: 'tool', id: 'pick-more', 'aria-haspopup': 'dialog', text: 'More', on: { click: function () { var items = some(); if (items.length) LAB.several(items, this, run); } } }));
      /* The selection takes the place of the chips under the bar, where it stays in reach on a long list. */
      var bar = $('pickbar');
      bar.textContent = '';
      bar.classList.toggle('tight', acts.length > 1);
      PICK.press = function (key) { /* the row keys, on what is ticked */
        var items = key === KEYS.menu || key === KEYS.trailing || key === KEYS.leading ? some() : [];
        if (!items.length) return;
        if (key === KEYS.menu) $('pick-more').click();
        else run(function () { return LAB.put(items, key === KEYS.trailing); });
      };
      [count, all].concat(runs, [el('button', { type: 'button', class: 'tool', id: 'pick-off', text: 'Cancel', on: { click: function () { PICK = null; drawInbox(); after(); } } })]).forEach(function (part) { bar.appendChild(part); });
    }
    return {
      tell: tell,
      head: function (title) { /* the first list on the screen offers Select, at the end of its heading line */
        if (PICK || !can || offered) return title;
        offered = true;
        return el('div', { class: 'lane-head' }, [title, el('button', { type: 'button', class: 'tool', id: 'pick-on', text: 'Select', on: { click: function () { startPick(''); } } })]);
      },
      card: function (id, card) { /* while ticking, a card is shown, not used: a press anywhere on it ticks its box */
        if (!PICK) return card;
        card.setAttribute('inert', '');
        if (found.indexOf(id) < 0) return card;
        var tick = el('input', { type: 'checkbox', 'data-pick': id, 'aria-label': LAB.titleOf(id), on: { change: function () { if (this.checked) PICK.ids[id] = true; else delete PICK.ids[id]; tell(); } } });
        tick.checked = !!PICK.ids[id];
        ticks.push(tick);
        return el('label', { class: 'pick-row' }, [tick, card]);
      }
    };
  }
  function startPick(id) { /* tick what is on the screen now, `id` first when one is given */
    closeSheet(); /* the panel would lie over the bar */
    PICK = { view: S.box, ids: {}, whole: {} }; /* `whole`: the lanes shown to their end since */
    if (id) PICK.ids[id] = true;
    drawInbox();
    var all = $('inbox').querySelectorAll('input[data-pick]'), to = all[0];
    for (var i = 0; i < all.length; i++) if (all[i].getAttribute('data-pick') === id) to = all[i];
    if (to) to.focus({ preventScroll: true });
  }
  (function () { /* the ways in beside Select: a finger held on a card, and the x key on a row */
    var HOLD_MS = 450, SLOP = 10, into = $('inbox'), timer = null, from = null, held = false, deaf = 0; /* `held`: the finger that began a selection is still down */
    function off() { clearTimeout(timer); timer = null; }
    into.addEventListener('pointerdown', function (ev) {
      off();
      if (ev.pointerType !== 'touch' || !ev.isPrimary || PICK || !LAB) return;
      var row = ev.target.closest('[data-labelled-id]');
      if (!row || ev.target.closest('.zodal-row-more, .zodal-swipe-actions, .ans-full, .ans-links, a')) return; /* an answer's own text is there to be selected */
      from = [ev.clientX, ev.clientY];
      timer = setTimeout(function () {
        timer = null;
        held = true; /* its lift must not press what is now under it, however late it comes */
        startPick(row.getAttribute('data-labelled-id'));
      }, HOLD_MS);
    });
    into.addEventListener('pointermove', function (ev) { if (timer && Math.abs(ev.clientX - from[0]) + Math.abs(ev.clientY - from[1]) > SLOP) off(); });
    window.addEventListener('pointerdown', function (ev) { if (ev.isPrimary) { held = false; deaf = 0; } }, true); /* a new press is meant */
    ['pointerup', 'pointercancel'].forEach(function (type) { window.addEventListener(type, function (ev) { off(); if (held && ev.isPrimary) { held = false; deaf = Date.now() + 350; } }, true); });
    document.addEventListener('click', function (ev) { if (held || Date.now() < deaf) { deaf = 0; ev.preventDefault(); ev.stopPropagation(); } }, true);
    into.addEventListener('contextmenu', function (ev) { if (timer || held || Date.now() < deaf) ev.preventDefault(); });
    document.addEventListener('keydown', function (ev) {
      if (ev.defaultPrevented || ev.repeat || ev.ctrlKey || ev.metaKey || ev.altKey || !LAB || S.lens !== 'inbox') return;
      var at = ev.target, key = ev.key.length === 1 ? ev.key.toLowerCase() : ev.key, box = at.matches && at.matches('input[data-pick]');
      if (!at.closest || (!box && at.closest('input, textarea, select, dialog, [contenteditable]')) || document.querySelector('dialog[open]')) return;
      if (PICK) { /* from the list, its bar, or nowhere in particular */
        if (key === 'x') { if (box) { ev.preventDefault(); at.click(); } }
        else if ([KEYS.trailing, KEYS.leading, KEYS.menu].indexOf(key) >= 0) { ev.preventDefault(); PICK.press(key); }
        return;
      }
      var row = key === 'x' && into.contains(at) && at.closest('[data-labelled-id]');
      if (row) { ev.preventDefault(); startPick(row.getAttribute('data-labelled-id')); }
    });
  })();
  function keptLane(view) { /* everything that holds one label: asks first, then answers, the newest first */
    var items = LAB.items(view), found = ['ask', 'answer'].reduce(function (out, kind) { return out.concat(items.filter(function (it) { return it.kind === kind; })); }, []);
    var pick = pickList(view, found.map(function (it) { return it.id; }));
    var box = el('section', { class: 'reg lane', id: 'kept' }, [pick.head(head(LAB.name(view), found.length))]);
    if (LAB.note(view)) box.appendChild(el('p', { class: 'reg-note', text: LAB.note(view) }));
    if (!found.length) box.appendChild(el('p', { class: 'calm', text: 'Nothing here now.' }));
    found.forEach(function (it) { box.appendChild(pick.card(it.id, it.kind === 'ask' ? askRow(it.node) : answerRow(it.row))); });
    var del = !PICK && LAB.holds(view) ? LAB.count(LAB.GONE) : 0;
    if (del) box.appendChild(more(del + ' deleted', LAB.GONE)); /* nothing leaves for good: what was deleted is listed, and comes back from there */
    pick.tell();
    return box;
  }
  function picking(at) { /* while a list is ticked, its bar stands where the chips were, held under the top bar */
    var on = !!PICK, bar = $('pickbar'), top = document.querySelector('.top');
    document.body.classList.toggle('picking', on);
    bar.hidden = !on;
    if (!on) { bar.textContent = ''; $('pick-note').hidden = true; if (LAB) LAB.closeMenu(); return; }
    document.body.style.setProperty('--pick-top', (top && getComputedStyle(top).position === 'sticky' ? top.offsetHeight : 0) + 'px');
    var back = at && !document.querySelector('dialog[open]') && document.querySelector(at);
    if (back) back.focus({ preventScroll: true });
  }
  var NO_PICK = { head: function (title) { return title; }, card: function (id, card) { return card; }, tell: function () {} }; /* a page without labels */
  var CHIPS = { ids: null, box: null, left: 0 };
  function fades() { /* which ends of the chip row have more beyond them */
    CHIPS.left = $('boxes').scrollLeft;
    fadeEnds($('boxes'));
  }
  function fadeEnds(row) { /* a row that scrolls says so where more of it lies beyond */
    var left = row.scrollLeft, more = row.scrollWidth - row.clientWidth - left;
    row.classList.toggle('fade-start', left > 2);
    row.classList.toggle('fade-end', more > 2);
  }
  function lensSight() { /* the pressed place in sight, then the fades: run again whenever a count changes a place's width */
    var seg = $('lenses'), on = seg.querySelector('[aria-pressed="true"]');
    if (on && seg.scrollWidth > seg.clientWidth) { var sr = seg.getBoundingClientRect(), br = on.getBoundingClientRect(); if (br.right > sr.right || br.left < sr.left) seg.scrollLeft += br.left < sr.left ? br.left - sr.left : br.right - sr.right; }
    lensFades();
  }
  function lensFades() { /* the bar's places scroll on a narrow phone: say so where more lies beyond, and keep the pressed one in sight */
    fadeEnds($('lenses'));
  }
  function viewFades() { fadeEnds($('views')); }
  $('views').addEventListener('scroll', viewFades, { passive: true });
  if (window.ResizeObserver) new ResizeObserver(viewFades).observe($('views')); else window.addEventListener('resize', viewFades);
  $('lenses').addEventListener('scroll', lensFades, { passive: true });
  window.addEventListener('resize', lensFades);
  $('boxes').addEventListener('scroll', fades, { passive: true });
  window.addEventListener('resize', fades);
  function drawInbox() {
    var into = $('inbox'), mine = asks(), theirs = unreadAnswers(), bar = $('boxes');
    if (LAB) LAB.closeMenu();
    var here = PICK && document.activeElement, box = here && here.getAttribute('data-pick'), at = box ? 'input[data-pick="' + box + '"]' : here && here.id && $('pickbar').contains(here) ? '#' + here.id : ''; /* where the keyboard is, to be found again */
    if (LAB) LAB.rows.closeAll(); /* the rows are drawn again: an open one, or its menu, would be left behind */
    /* All carries no number: asks are things to do and unread answers are things to read, and their sum is neither.
       With one lane and nothing labelled there is nothing to filter, so no row of chips. */
    var kept = LAB ? LAB.views() : [];
    var boxes = ANSWERS ? [['all', 'All', null], ['asks', 'Asks', mine.length], ['answers', 'Answers', unreadCount()]] : kept.length ? [['all', 'All', null]] : [];
    boxes = boxes.concat(kept);
    if (LAB && LAB.isView(S.box) && !kept.some(function (v) { return v[0] === S.box; })) S.box = 'all'; /* a label nothing holds any more */
    bar.textContent = '';
    bar.hidden = !boxes.length;
    boxes.forEach(function (b) {
      bar.appendChild(el('button', { type: 'button', class: 'pick', 'data-box': b[0], 'aria-pressed': String(b[0] === S.box), on: { click: function () { if (b[0] === S.box) return; var step = placeOfBox(b[0]) && !placeOfBox(S.box); /* a label's list is a place gone to; the lanes are one screen filtered */ press(this); S.box = b[0]; writeHash(step); render(); window.scrollTo(0, 0); } } }, [b[1], b[2] === null ? null : el('span', { class: 'n', text: String(b[2]) })]));
    });
    /* The row of chips scrolls. A chip that has just appeared is brought into sight (the toast speaks of it);
       otherwise the chosen one is, when the choice changed. Its ends fade where more lies beyond. */
    var ids = boxes.map(function (b) { return b[0]; }), fresh = CHIPS.ids ? ids.filter(function (id) { return CHIPS.ids.indexOf(id) < 0; })[0] : null;
    var show = fresh ? bar.querySelector('[data-box="' + fresh + '"]') : (CHIPS.box !== S.box ? bar.querySelector('[aria-pressed="true"]') : null);
    if (show && bar.scrollWidth > bar.clientWidth) bar.scrollLeft = Math.max(0, show.offsetLeft - (bar.clientWidth - show.offsetWidth) / 2);
    else if (CHIPS.left) bar.scrollLeft = CHIPS.left;
    CHIPS.ids = ids; CHIPS.box = S.box;
    fades();
    into.textContent = '';
    if (LAB) into.appendChild(LAB.notice); /* labels that could not be sent, if any */
    var late = quietMachines();
    if (late) into.appendChild(late);
    if (S.box !== 'all' && S.box !== 'asks') LOOKED.drew(null); /* what was put away or brought back here is noted, and no ask is seen */
    if (LAB && LAB.isView(S.box)) { into.appendChild(keptLane(S.box)); picking(at); return; }
    var short = S.box === 'all', whole = (PICK && PICK.whole) || {}, askCap = short && !whole.asks ? asksShown() : Infinity, answerCap = short && !whole.answers ? 2 : Infinity;
    if (S.box === 'answers') mine = [];
    theirs = !ANSWERS || S.box === 'asks' ? [] : short ? theirs.filter(function (a) { return !a.read; }) : theirs;
    var pick = LAB ? pickList(S.box, mine.slice(0, askCap).map(askItem).concat(theirs.slice(0, answerCap).map(function (a) { return a.id; })).filter(LAB.has)) : NO_PICK;
    if (S.box !== 'answers') into.appendChild(asksLane(mine, askCap, pick));
    if (ANSWERS && S.box !== 'asks') into.appendChild(answersLane(theirs, answerCap, S.box === 'answers', pick));
    pick.tell();
    picking(at);
    if (!short || PICK) return;
    var rest = el('section', { class: 'reg lane', id: 'not-waiting' }, [el('h2', { class: 'quiet', text: 'Not waiting on you' })]);
    [['Working', BY_CLASS.working], ['Can be closed', BY_CLASS.closable], ['Quiet', BY_CLASS.quiet]].forEach(function (g) {
      var made = listOf(g[0], g[1], false, 12);
      if (made) rest.appendChild(made);
    });
    if (rest.children.length > 1) into.appendChild(rest);
  }

  /* ---------- the board: one card per place ---------- */
  function drawBoard() {
    var into = $('board');
    into.textContent = '';
    var groups = {};
    SESSIONS.forEach(function (n) { if (cls(n) === 'gone' || (S.only && cls(n) !== S.only)) return; var p = placeOf(n.id) || 'none'; (groups[p] = groups[p] || []).push(n); });
    var rank = function (list) { return [list.filter(function (n) { return cls(n) === 'needs'; }).length, list.filter(function (n) { return cls(n) === 'working'; }).length, list.length]; };
    var keys = Object.keys(groups).sort(function (a, b) { var x = rank(groups[a]), y = rank(groups[b]); return (y[0] - x[0]) || (y[1] - x[1]) || (y[2] - x[2]); });
    keys.forEach(function (p) {
      var list = groups[p].sort(byInterest), counts = CLASSES.map(function (c) { return [c, list.filter(function (n) { return cls(n) === c; }).length]; }).filter(function (c) { return c[1]; });
      var card = el('details', { class: 'card' + (counts[0][0] === 'needs' ? ' hot' : ''), open: S.only ? '' : null }, [el('summary', {}, [
        el('span', { class: 'card-name', text: p === 'none' ? 'no folder' : label(p) }),
        el('span', { class: 'card-dots' }, counts.map(function (c) { return el('span', { class: 'tally ' + c[0], text: c[1] + ' ' + CLASS_WORDS[c[0]] }); })),
        list[0] && cls(list[0]) === 'needs' && !S.only ? el('span', { class: 'card-say', text: rowAsk(list[0]) }) : null])]);
      list.forEach(function (n) { card.appendChild(docketRow(n)); });
      into.appendChild(card);
    });
    if (S.only) into.appendChild(el('p', { class: 'only-end' }, ['Only ' + those(S.only) + '.', el('button', { type: 'button', class: 'tool', text: 'Show all', on: { click: function () { /* the strip has scrolled away by here */
      var was = S.only;
      showOnly('');
      window.scrollTo(0, 0); into.scrollTop = 0;
      $('strip').querySelector('[data-only="' + was + '"]').focus({ preventScroll: true });
    } } })]));
  }

  /* ---------- approvals: the messages that go out only on the person's yes ----------
     Read from the console store while the page is open, never from the baked document:
     a count that was true a minute ago is the one thing this place must not show. One
     test (held) says what waits; the number beside the name is how many rows it finds. */
  var AP = { state: APPROVALS_ON ? 'loading' : 'off', slow: false, error: '', code: '', checked: null, last: null, docs: [], sent: {}, busy: {}, failed: {}, landed: '', db: null, intents: null };
  var POLL = ((CFG.console && CFG.console.poll) || 20) * 1000;
  var TAP_WAIT = 90000; /* how long a tap may go unanswered before the page offers the buttons again */
  function held(d) { /* the same test as the command line's (intents.held): past its expiry it still waits until the courier settles it */
    var a = d && d.approval;
    return !!a && d.delivery === 'approval' && a.state === 'pending';
  }
  function tapOf(id) { /* the newest Approve or Decline for this message: the store's copy, else the one just sent */
    var found = null;
    AP.docs.forEach(function (x) { var d = x.d; if ((d.kind === 'approve' || d.kind === 'decline') && d.of === id && (!found || String(d.at || '') > String(found.at || ''))) found = d; });
    var mine = AP.sent[id] || null;
    return found && mine ? (String(mine.at) > String(found.at || '') ? mine : found) : (found || mine);
  }
  function answered(id) { /* tapped, and the courier has not yet said what became of it */
    var t = tapOf(id);
    return !!t && (t.status || 'queued') === 'queued' && Math.abs(Date.now() - Date.parse(t.at || '')) < TAP_WAIT; /* either clock may run ahead */
  }
  function apRows() { return AP.docs.filter(function (x) { return held(x.d); }).sort(function (a, b) { return String(a.d.approval.asked_at || '') < String(b.d.approval.asked_at || '') ? -1 : 1; }); }
  function apOpen() { return apRows().filter(function (x) { return !answered(x.id); }); }
  function why(err) { return err && err.code === 'signed-out' ? 'you are signed out' : err && err.code ? String(err.message) : 'no connection'; }
  function shortId(id) { var tail = String(id).split('-').pop(); return tail.slice(0, 4); }
  function until(iso) {
    var m = Math.round((Date.parse(iso) - Date.now()) / 60000);
    return isNaN(m) ? '' : m < 1 ? 'in under a minute' : m < 60 ? 'in ' + m + ' min' : m < 2880 ? 'in ' + Math.round(m / 60) + ' h' : 'in ' + Math.round(m / 1440) + ' d';
  }
  function around() { /* the window around this frame when it is this site's own, else this window */
    try { if (window.top !== window && window.top.location.origin === location.origin) return window.top; } catch (e) { /* another origin */ }
    return window;
  }
  function pageAddress() { var w = around(); return w.location.origin + w.location.pathname; } /* the address people open */
  function approvalLink(id) { return pageAddress() + '#approvals/' + encodeURIComponent(id); }
  function apBadge() {
    var btn = $('lens-approvals'), b = $('ap-badge');
    if (!btn || !b) return;
    var old = AP.state === 'ok' && !!AP.checked && Date.now() - AP.checked > 3 * POLL; /* a read that hangs leaves the last count on screen: say it is not known */
    var unsure = old || AP.state === 'failed' || (AP.state === 'loading' && AP.slow), n = AP.state === 'ok' ? apOpen().length : AP.last;
    var text = unsure ? (n ? n + '?' : '?') : (n ? String(n) : '');
    b.textContent = text;
    b.hidden = !text;
    b.className = 'badge' + (unsure ? ' unsure' : '');
    btn.setAttribute('aria-label', WORD.label + (unsure ? ', could not check' + (n ? ', ' + n + ' waiting when last checked' : '') : n ? ', ' + n + ' waiting' : ''));
    lensSight(); /* the count changed the place's width */
  }
  function apSig() { /* everything the place draws, as one string */
    return JSON.stringify([AP.state, AP.error, AP.code, AP.last, S.approval, AP.busy, AP.failed, AP.docs.filter(function (x) { return x.d.approval || x.d.of; }).map(function (x) {
      var t = tapOf(x.id);
      return [x.id, x.d.delivery, (x.d.approval || {}).state, x.d.status, x.d.answer, x.d.of, answered(x.id), t && t.status, Date.parse((x.d.approval || {}).expires_at || '') <= Date.now()];
    })]);
  }
  function apPaint() {
    apBadge();
    if (S.lens !== 'approvals') return;
    var sig = apSig(), shown = $('ap-checked');
    if (sig === AP.drawn && shown) { shown.textContent = AP.checked ? 'checked ' + clock(AP.checked.toISOString()) : ''; return; }
    drawApprovals();
  }
  function signIn() { /* signed out: load the page people open again, on this place, so its own login can run */
    var w = around();
    w.location.href = pageAddress() + '#' + WORD.slug;
    w.location.reload();
  }
  function apRefresh() { if (AP.db && AP.db.refresh) AP.db.refresh(); }
  function apStart() {
    if (!APPROVALS_ON) return;
    try {
      AP.db = cnHttpStore.make(CFG.console.url, { pollSeconds: POLL / 1000 });
      AP.intents = AP.db.collection('intents');
    } catch (e) { AP.state = 'failed'; AP.error = 'the store could not be opened'; return; }
    /* Not answered within a second: say the count is not known, never an empty badge that reads as none. */
    setTimeout(function () { if (AP.state === 'loading') { AP.slow = true; apPaint(); } }, 1000);
    AP.intents.onSnapshot(function (snap) {
      AP.docs = ((snap && snap.docs) || []).map(function (x) { return { id: x.id, d: x.data() || {} }; });
      AP.state = 'ok'; AP.error = ''; AP.code = ''; AP.checked = new Date();
      Object.keys(AP.sent).forEach(function (id) { if (!AP.docs.some(function (x) { return x.id === id && held(x.d); })) delete AP.sent[id]; });
      AP.last = apOpen().length;
      apPaint();
      if (S.find === '') drawFind();
    }, function (err) { AP.state = 'failed'; AP.error = why(err); AP.code = (err && err.code) || ''; apPaint(); });
    window.addEventListener('pageshow', function (ev) { if (ev.persisted) apRefresh(); });
    setInterval(apBadge, POLL);
    document.addEventListener('visibilitychange', apBadge);
  }
  function apSend(x, kind) {
    if (AP.busy[x.id]) return;
    var d = x.d;
    AP.busy[x.id] = kind; delete AP.failed[x.id];
    apPaint(); /* the press is acknowledged before anything is sent */
    AP.intents.add({ kind: kind, of: x.id, session: d.session || '', home: d.home || '', text: d.text || '', at: new Date().toISOString(), status: 'queued', source: 'console' }).then(function () {
      delete AP.busy[x.id];
      AP.sent[x.id] = { kind: kind, at: new Date().toISOString(), status: 'queued' };
      AP.last = apOpen().length;
      apPaint();
      setTimeout(apPaint, TAP_WAIT + 500);
    }, function (err) {
      delete AP.busy[x.id];
      AP.failed[x.id] = 'Not sent: ' + why(err) + '. ' + (err && err.code === 'signed-out' ? 'Sign in and tap again.' : 'Tap again.');
      apPaint();
    });
  }
  function copyLink(btn, id) {
    var link = approvalLink(id), done = function (ok) { btn.textContent = ok ? 'Link copied' : 'Could not copy'; setTimeout(function () { btn.textContent = 'Copy link'; }, 2000); };
    press(btn);
    copyText(link).then(done);
  }
  function apTitle(d) { /* what an approval is, in a few words: a limit raise, a held action, a message */
    if (d.kind === 'limit') return 'Limit raise for ' + String((d.limit || {}).source || d.source || '?');
    if (d.kind === 'action') return 'Held action: ' + String((d.action || {}).name || '?');
    return 'Message to ' + String(d.session || '?');
  }
  function apCard(x) {
    var d = x.d, a = d.approval || {}, tap = tapOf(x.id), sent = answered(x.id), busy = AP.busy[x.id] || '';
    var head = el('p', { class: 'ap-to' }, d.kind === 'limit'
      ? [el('b', { text: 'Limit raise' }), ' for ', el('b', { text: String((d.limit || {}).source || d.source || '?') })]
      : d.kind === 'action'
        ? [el('b', { text: 'Held action' }), ': ', el('b', { text: String((d.action || {}).name || '?') })]
        : [el('b', { text: d.kind === 'ask' ? 'Question' : 'Message' }), ' to ', el('b', { text: String(d.session || '?') + (d.home ? '@' + d.home : '') })]);
    head.appendChild(el('span', { class: 'ap-id', text: shortId(x.id) }));
    var card = el('article', { class: 'ap-card' + (S.approval === x.id ? ' is-target' : ''), id: 'approval-' + x.id, 'aria-busy': busy ? 'true' : null }, [
      head,
      el('p', { class: 'ap-meta', text: 'from ' + String(d.source || '?') + ' · asked ' + clock(a.asked_at) + (a.asked_at ? ', ' + age(a.asked_at) : '') }),
      el('p', { class: 'ap-words', text: String(d.text || '') }),
      el('p', { class: 'ap-meta', text: Date.parse(a.expires_at || '') <= Date.now() ? 'Expired at ' + clock(a.expires_at) + ' by this device’s clock; the courier settles it within a minute.' : 'Expires ' + clock(a.expires_at) + (a.expires_at ? ', ' + until(a.expires_at) : '') + '.' })
    ]);
    var said = '';
    if (sent) said = tap.kind === 'approve' ? (d.kind === 'action' ? 'Approved. It runs within a minute.' : 'Approved. It goes out within a minute.') : (d.kind === 'action' ? 'Declined. Nothing will be run.' : 'Declined. Nothing will be sent.');
    else if (AP.failed[x.id]) said = AP.failed[x.id];
    else if (tap && (tap.status || 'queued') === 'queued') said = 'No answer from the courier yet; the message still waits. You can tap again.';
    else if (tap) said = 'The courier did not take that' + (tap.answer ? ': ' + tap.answer : '') + '. The message still waits.';
    if (said) card.appendChild(el('p', { class: 'ap-said' + (sent ? ' ok' : ''), role: sent ? 'status' : 'alert', text: said }));
    var acts = el('div', { class: 'ap-acts' });
    if (!sent) [['approve', 'Approve', 'Approving…', 'btn solid'], ['decline', 'Decline', 'Declining…', 'btn']].forEach(function (b) {
      acts.appendChild(el('button', { type: 'button', class: b[3], 'data-pending': busy === b[0] ? '' : null, 'aria-disabled': busy ? 'true' : null, text: busy === b[0] ? b[2] : b[1],
        on: { click: function () { if (AP.busy[x.id]) return; press(this); apSend(x, b[0]); } } }));
    });
    acts.appendChild(el('button', { type: 'button', class: 'ap-copy', text: 'Copy link', on: { click: function () { copyLink(this, x.id); } } }));
    card.appendChild(acts);
    return card;
  }
  function settledSays(d) { /* what became of a message that no longer waits, in words */
    var a = d.approval || {}, at = clock(a.decided_at || d.answered_at || a.expires_at || ''), when = at ? ' at ' + at : '';
    var act = d.kind === 'action', none = act ? '; nothing was run' : '; nothing was sent'; /* a held action runs, a message is sent */
    var how = a.state === 'approved' ? 'approved' + when + (d.answer ? ' (' + d.answer + ')' : '')
      : a.state === 'declined' ? 'declined' + when + none
      : a.state === 'withdrawn' ? (act ? 'withdrawn on the page' : 'withdrawn by its sender') + when + none
      : a.state === 'superseded' ? 'replaced by a newer request' + when + '; nothing was applied'
      : a.state === 'expired' ? 'it expired' + (a.expires_at ? ' at ' + clock(a.expires_at) : '') + ' without an answer' + none
      : 'it no longer waits' + (d.answer ? ' (' + d.answer + ')' : '');
    return 'This approval is settled: ' + how + '. Nothing is left to do.';
  }
  function linkNote(rows) { /* a followed link always ends in words: found, settled, unknown, or could not check */
    var id = S.approval;
    if (!id) return null;
    if (rows.some(function (x) { return x.id === id; })) return null; /* found: its card is marked */
    var doc = AP.docs.filter(function (x) { return x.id === id; })[0];
    if (doc && doc.d.approval) return el('p', { class: 'ap-note', role: 'status', text: settledSays(doc.d) });
    if (AP.state === 'loading') return el('p', { class: 'ap-note', role: 'status', 'aria-busy': 'true', text: 'Looking for this approval…' });
    if (AP.state === 'failed' && !AP.checked) return el('p', { class: 'ap-note', role: 'alert', text: 'Could not check this link: ' + AP.error + '.' });
    return el('p', { class: 'ap-note', role: 'status', text: 'No approval with the id ' + shortId(id) + ' here. It may have been cleared from this page’s record, or belong to another machine’s page.' });
  }
  function drawApprovals() {
    var into = $('approvals'), rows = apRows(), open = rows.filter(function (x) { return !answered(x.id); });
    AP.drawn = apSig();
    into.textContent = '';
    into.appendChild(el('div', { class: 'ap-head' }, [
      el('h2', { text: WORD.label }),
      el('span', { class: 'count', text: AP.state !== 'loading' && open.length ? open.length + ' waiting' : '' }),
      el('span', { class: 'ap-checked', id: 'ap-checked', text: AP.checked ? 'checked ' + clock(AP.checked.toISOString()) : '' })]));
    into.appendChild(el('p', { class: 'reg-note', text: WORD.says }));
    if (AP.state === 'failed') {
      var then = AP.checked ? ' Last checked ' + clock(AP.checked.toISOString()) + '; ' + (AP.last ? AP.last + (AP.last === 1 ? ' was' : ' were') : 'none were') + ' waiting then.' : '';
      into.appendChild(el('div', { class: 'ap-warn', role: 'alert' }, [
        el('p', { text: 'Could not check for approvals: ' + AP.error + '.' + then }),
        AP.code === 'signed-out'
          ? el('button', { type: 'button', class: 'btn', text: 'Sign in', on: { click: function () { press(this); this.textContent = 'Opening…'; this.setAttribute('aria-busy', 'true'); signIn(); } } })
          : el('button', { type: 'button', class: 'btn', text: 'Try again', on: { click: function () { press(this); this.textContent = 'Checking…'; this.setAttribute('aria-busy', 'true'); apRefresh(); } } })]));
    } else if (AP.state === 'loading') into.appendChild(el('p', { class: 'calm', 'aria-busy': 'true', text: 'Checking for approvals…' }));
    var note = linkNote(rows);
    if (note) into.appendChild(note);
    rows.forEach(function (x) { into.appendChild(apCard(x)); });
    if (AP.state === 'ok' && !rows.length) into.appendChild(el('p', { class: 'calm', text: WORD.empty }));
    var today = new Date().toDateString(), done = AP.docs.filter(function (x) { var a = x.d.approval; return a && a.state && !held(x.d) && new Date(a.decided_at || x.d.answered_at || a.asked_at || 0).toDateString() === today; });
    if (done.length) {
      var fold = el('details', { class: 'more ap-done' }, [el('summary', { text: 'Settled today (' + done.length + ')' })]);
      done.forEach(function (x) {
        var d = x.d;
        fold.appendChild(el('p', { class: 'ap-was' }, [el('b', { text: apTitle(d) }), ' ' + settledSays(d).replace('This approval is settled: ', '').replace(' Nothing is left to do.', '')]));
      });
      into.appendChild(fold);
    }
    /* A link to one of them lands on it once, after the store has answered. */
    if (S.approval && AP.landed !== S.approval && AP.state !== 'loading') {
      AP.landed = S.approval;
      var target = document.getElementById('approval-' + S.approval);
      if (target && target.scrollIntoView) target.scrollIntoView({ block: 'start' });
    }
  }
  /* ---------- the pile: what the owner said to "Add to My Pile" ----------
     The Pile is an app of its own (openloops' Pile page, at CFG.pile.app); this page links to
     it from its bar, with a plain count, and finds its items in search. The count is read
     live from the owner's phone board (openloops), mounted on this site: its pile.json (the
     open captures), its outbox (every tap) and its receipts (what the Mac made of each), put
     together by openloops' own script (cnPileKit, inlined: openloops.board.pile_kit), so the
     count is the Pile app's own. This page writes nothing to the pile. */
  var PK = typeof cnPileKit !== 'undefined' ? cnPileKit : null;
  var PILE_ON = !!(CFG.pile && CFG.pile.api && CFG.pile.app && PK);
  var PL = { state: PILE_ON ? 'loading' : 'off', items: [], evs: {}, receipts: {}, etag: { outbox: null, receipts: null } };
  var PILE_POLL = ((CFG.pile && CFG.pile.poll) || 60) * 1000;
  function plGet(path, etag) {
    return fetch(CFG.pile.api + '/' + path, { credentials: 'same-origin', cache: 'no-store', headers: etag ? { 'If-None-Match': etag } : {} }).then(function (r) {
      if (r.status === 304) return null;
      if (!r.ok) throw new Error(String(r.status));
      return r.json().then(function (j) { return { json: j, etag: r.headers.get('ETag') }; });
    });
  }
  function plListing(name) { /* a collection of the board's store, by id; unchanged since the last read: the copy we have */
    return plGet('board-store/' + name, PL.etag[name]).then(function (got) {
      if (!got) return null;
      PL.etag[name] = got.etag;
      var by = {};
      ((got.json && got.json.docs) || []).forEach(function (d) { if (d && d.id && d.data) by[d.id] = d.data; });
      return by;
    });
  }
  function plRead() {
    if (!PILE_ON) return Promise.resolve();
    return Promise.all([plGet('board/pile.json'), plListing('outbox'), plListing('receipts')]).then(function (got) {
      PL.items = PK.pileData(got[0] && got[0].json).items;
      if (got[1]) { PL.evs = {}; Object.keys(got[1]).forEach(function (id) { var e = got[1][id]; if (String(e.task_id || '').indexOf('pile:') === 0) PL.evs[id] = e; }); }
      if (got[2]) PL.receipts = got[2];
      PL.state = 'ok';
    }, function () { PL.state = 'failed'; }).then(plBadge);
  }
  function plRows() { return PK.pileRows(PL.items, Date.now(), Object.keys(PL.evs).map(function (id) { return PL.evs[id]; }), PL.receipts, { oldestFirst: true }); }
  function plItem(n) { return PL.items.filter(function (x) { return x.number === n; })[0] || {}; }
  function pileAddress(item) { /* the Pile app, with the way back to this page as it is now */
    var w = around(), here = w.location.pathname + w.location.search + w.location.hash;
    return CFG.pile.app + '?back=' + encodeURIComponent(here) + '&from=' + encodeURIComponent(document.title || 'Back') + (item ? '#' + item : '');
  }
  function toPile(item) { around().location.assign(pileAddress(item)); }
  function plBadge() {
    var a = $('lens-pile'), b = $('pile-n');
    if (!a || !b) return;
    var n = PL.state === 'ok' ? plRows().length : null, unsure = PL.state === 'failed';
    b.textContent = n === null ? (unsure ? '?' : '') : String(n);
    b.hidden = !b.textContent;
    a.setAttribute('aria-label', 'Pile' + (n === null ? (unsure ? ', could not check' : '') : ', ' + n + ' open') + ', opens the Pile app');
    lensSight();
  }
  function plStart() {
    if (!PILE_ON) return;
    plRead();
    setInterval(function () { if (!document.hidden) plRead(); }, PILE_POLL);
    document.addEventListener('visibilitychange', function () { if (!document.hidden) plRead(); });
  }
  function pileRecs() { /* the pile is read live, so it is found live too; choosing one opens it in the Pile app */
    if (!PILE_ON || PL.state !== 'ok') return [];
    return plRows().map(function (r) {
      var item = plItem(r.number);
      return rec('pile', 'pile:' + r.number, r.first, item.hint || '', r.rest, item.created, false,
        function () { leaveFind(); toPile(r.number); }, '#' + r.number, [String(r.number), '#' + r.number]);
    });
  }
  var FORMS = [['map', 'Map'], ['board', 'Board']]; /* the two forms of the Sessions place (#332) */
  var lastForm = OPENS_ON === 'board' ? 'board' : 'map';
  function inSessions() { return S.lens === 'map' || S.lens === 'board'; }
  function formsSwitch() { /* one switch, in one place for both forms: the board takes the map's place under it */
    var group = el('div', { class: 'seg forms', role: 'group', 'aria-label': 'Map or board' });
    chips(group, FORMS, S.lens, function (v) {
      pickLens(v);
      var now = $('forms').querySelector('[aria-pressed="true"]'); /* the buttons were drawn again: keep the keyboard on the switch */
      if (now) now.focus({ preventScroll: true });
    });
    return group;
  }
  function pickLens(v) {
    var form = inSessions() && (v === 'map' || v === 'board' || v === 'sessions'); /* the same place in another form */
    if (v === 'sessions') v = inSessions() ? S.lens : lastForm; /* back to the form last used */
    if (v === 'map' || v === 'board') lastForm = v;
    var into = S.lens !== v && !form; /* another place, not the other form of this one: Back returns to where one was */
    S.lens = v;
    if (v !== 'approvals') S.approval = '';
    writeHash(into);
    if (into && v === 'approvals') apRefresh();
    render();
    if (!form) window.scrollTo(0, 0); /* the switch stays where the finger is */
  }

  /* ---------- search: one box over everything the page holds ----------
     A scan of every record on every keystroke: a few thousand short records need no index
     and no library. Ranked by tiers, not one blended score (an exact id, the start of an
     id, a title or name at its start, at a word's start, inside a word, the body), and
     within a tier what waits on the person first, then the newest. */
  var FIND = { kind: '', needs: false, pushed: false, recs: null, first: null, from: null };
  var FIND_KINDS = [['approval', 'Approvals'], ['pile', 'Pile'], ['ask', 'Asks'], ['answer', 'Answers'], ['session', 'Sessions'], ['place', 'Places'], ['ref', 'Issues and pages'], ['go', 'Go to']];
  var KIND_WORD = { approval: 'approval', pile: 'pile item', ask: 'ask', answer: 'answer', session: 'session', place: 'place', ref: '', go: '' };
  function low(text) { return String(text || '').toLowerCase(); }
  function rec(kind, id, title, name, body, time, open, go, meta, ids) { /* ids: what a person is shown or told of the id, and nothing derived from it */
    return { kind: kind, id: String(id), ids: (ids || []).map(low), title: String(title || ''), ltitle: low(title), lname: low(name), lbody: low(body),
      time: Date.parse(time || '') || 0, open: !!open, go: go, meta: meta || '' };
  }
  var findLater = null;
  function flushFind() { if (findLater !== null) { clearTimeout(findLater); findLater = null; writeHash(); } }
  function leaveFind() { /* nothing stays open over what was found; the kind and the filter stay, for coming back to the list as it was */
    flushFind();
    S.find = null; hideFind();
    if (!$('sheet').hidden) hideSheet();
    sheetPushed = false; layersOpen(false);
  }
  function goNode(id) { leaveFind(); S.sel = ''; select(id, true); }
  function goLens(lens, box) { leaveFind(); if (lens === 'sessions') lens = inSessions() ? S.lens : lastForm; S.lens = lens; S.box = box || 'all'; if (lens !== 'approvals') S.approval = ''; writeHash(true); render(); window.scrollTo(0, 0); }
  function goApproval(id) { leaveFind(); S.lens = 'approvals'; S.approval = id; AP.landed = ''; writeHash(true); render(); }
  function goAnswer(a) {
    goLens('inbox', 'answers');
    var at = (ANSWERS ? ANSWERS.rows : []).indexOf(a), row = Array.prototype.filter.call($('inbox').querySelectorAll('details.ans'), function (r) { return r.getAttribute('data-at') === String(at); })[0];
    if (row) { row.open = true; row.scrollIntoView({ block: 'start' }); }
  }
  function openAsked() { /* a link to one item, ?answer=<id>, ?ask=, ?session= or ?approval=, whole or its start: that item, else the search on it, which says in words that it is not here (#332) */
    var w = around(), given = new URLSearchParams(w.location.search), kind = ['approval', 'answer', 'ask', 'session'].filter(function (k) { return given.get(k); })[0];
    if (!kind) return;
    var whole = given.get(kind).trim(), id = low(whole), kinds = kind === 'ask' || kind === 'session' ? ['ask', 'session'] : [kind]; /* a session asks or does not by the time a link is opened */
    ['approval', 'answer', 'ask', 'session'].forEach(function (k) { given.delete(k); });
    var rest = given.toString();
    try { w.history.replaceState(w.history.state, '', w.location.pathname + (rest ? '?' + rest : '') + w.location.hash); } catch (e) { /* a sandboxed frame: the link opens it again on a reload */ }
    if (kind === 'approval' && APPROVALS_ON) { goApproval(whole); return; } /* the place says what became of it */
    var hits = staticRecs().filter(function (r) { return kinds.indexOf(r.kind) >= 0 && r.ids.concat(low(r.id)).some(function (i) { return i === id || (id.length >= 4 && i.indexOf(id) === 0); }); });
    var exact = hits.filter(function (r) { return r.ids.concat(low(r.id)).indexOf(id) >= 0; });
    if (exact.length) hits = exact;
    if (hits.length === 1) hits[0].go();
    else { S.find = id.replace(/^session:/, ''); writeHash(); showFind(false); }
  }
  function staticRecs() {
    var out = [];
    SESSIONS.forEach(function (n) {
      var d = n.data, place = placeOf(n.id), where = place ? label(place) : '', needs = cls(n) === 'needs', ask = rowAsk(n);
      out.push(rec(needs ? 'ask' : 'session', n.id, needs && ask ? ask : d.label, d.label + ' ' + where + (MACHINES.length && d.machine ? ' ' + d.machine : ''), d.whole || plainAsk(n), d.said_at || d.since, needs, function () { goNode(n.id); },
        needs ? d.label + (where ? ' · ' + where : '') : says(n) + (where ? ' · ' + where : ''), [n.id.replace(/^session:/, '')])); /* a session's name is its title: not said twice */
    });
    (ANSWERS ? ANSWERS.rows : []).forEach(function (a) {
      out.push(rec('answer', a.id || a.q, plain(a.q), a.who + (a.machine ? ' ' + a.machine : ''), (a.gist || '') + ' ' + (a.a || ''), a.answered || a.asked, true, function () { goAnswer(a); }, a.who || '', a.id ? [a.id] : []));
    });
    DOC.nodes.forEach(function (n) {
      var d = n.data;
      if (n.type === 'repo' || n.type === 'folder') out.push(rec('place', n.id, d.label, d.org || d.path || '', '', '', false, function () { goNode(n.id); }, n.type === 'repo' ? 'repository' : 'folder'));
      else if (n.type === 'issue' || n.type === 'pr' || n.type === 'doc') out.push(rec('ref', n.id, d.label, d.repo || '', '', '', false, function () { goNode(n.id); }, n.type === 'pr' ? 'pull request' : n.type === 'doc' ? 'page' : 'issue'));
    });
    var places = [['inbox', 'Inbox', ''], ['sessions', 'Sessions', 'map board']]; /* the bar's places; Map and Board are found as Sessions */
    if (APPROVALS_ON) places.unshift(['approvals', WORD.label, '']);
    places.forEach(function (v) { out.push(rec('go', 'lens:' + v[0], v[1], v[2], '', '', false, function () { goLens(v[0]); }, 'on this page')); });
    Array.prototype.forEach.call($('nav').querySelectorAll('a'), function (a) {
      out.push(rec('go', 'page:' + a.getAttribute('href'), a.textContent, '', '', '', false, function () { leaveFind(); around().location.href = a.href; }, 'another page'));
    });
    return out;
  }
  function liveRecs() { /* what waits for a yes is read live, so it is found live too; so is the pile */
    return apLiveRecs().concat(pileRecs());
  }
  function apLiveRecs() {
    return apRows().map(function (x) {
      var d = x.d;
      return rec('approval', x.id, apTitle(d),
        String(d.session || '') + ' ' + String(d.source || ''), d.text, (d.approval || {}).asked_at, true, function () { goApproval(x.id); }, shortId(x.id) + ' · from ' + String(d.source || '?'), [x.id, String(x.id).split('-').pop()]);
    });
  }
  function parseFind(q) { /* the words to match, and a time term taken out of them: 2h, 3d, 1w, today, yesterday */
    var p = { words: [], since: 0, until: 0, says: '', terms: [] };
    low(q).split(/\s+/).forEach(function (w) {
      if (!w) return;
      var m = /^(\d{1,3})([hdw])$/.exec(w), day = new Date();
      day.setHours(0, 0, 0, 0);
      if (m && Number(m[1]) > 0) { p.since = Date.now() - Number(m[1]) * { h: 3600e3, d: 86400e3, w: 604800e3 }[m[2]]; p.until = 0; p.says = 'last ' + m[1] + ' ' + { h: 'hour', d: 'day', w: 'week' }[m[2]] + (m[1] === '1' ? '' : 's'); p.terms.push(w); }
      else if (w === 'today') { p.since = day.getTime(); p.until = 0; p.says = 'today'; p.terms.push(w); }
      else if (w === 'yesterday') { p.until = day.getTime(); p.since = p.until - 86400e3; p.says = 'yesterday'; p.terms.push(w); }
      else p.words.push(w);
    });
    return p;
  }
  function tierOf(r, w) {
    if (r.ids.indexOf(w) >= 0) return 0;
    if (w.length >= 4 && r.ids.some(function (i) { return i.indexOf(w) === 0; })) return 1;
    var best = 9;
    [r.ltitle, r.lname].forEach(function (f) { var i = f.indexOf(w); if (i >= 0) best = Math.min(best, i === 0 ? 2 : /[^a-z0-9]/.test(f.charAt(i - 1)) ? 3 : 4); });
    return best === 9 && r.lbody.indexOf(w) >= 0 ? 5 : best;
  }
  function findAll(q) {
    var p = parseFind(q), out = [];
    FIND.recs = FIND.recs || staticRecs();
    FIND.recs.concat(liveRecs()).forEach(function (r) {
      if (p.since && !(r.time >= p.since && (!p.until || r.time < p.until))) return;
      if (FIND.needs && !r.open) return;
      var tier = 0, sum = 0;
      for (var i = 0; i < p.words.length; i++) { var t = tierOf(r, p.words[i]); if (t === 9) return; tier = Math.max(tier, t); sum += t; }
      out.push({ r: r, tier: tier, sum: sum });
    });
    out.sort(function (a, b) { return (a.tier - b.tier) || (a.sum - b.sum) || ((b.r.open ? 1 : 0) - (a.r.open ? 1 : 0)) || (b.r.time - a.r.time) || (a.r.ltitle < b.r.ltitle ? -1 : 1); });
    return { hits: out, p: p };
  }
  function recall() { try { var v = JSON.parse(sessionStorage.getItem('crowsnest:relations:found') || '[]'); return Array.isArray(v) ? v : []; } catch (e) { return []; } }
  function findRow(r, lead) {
    var seen = [low(r.title)], parts = [KIND_WORD[r.kind]].concat(String(r.meta || '').split(' · ')).concat(r.time ? [age(new Date(r.time).toISOString())] : []);
    var meta = parts.filter(function (part) { var l = low(part); if (!l || seen.indexOf(l) >= 0) return false; seen.push(l); return true; }).join(' · ');
    return el('button', { class: 'row find-row', type: 'button', 'data-kind': r.kind, on: { click: function () {
      press(this);
      try { sessionStorage.setItem('crowsnest:relations:found', JSON.stringify([r.id].concat(recall().filter(function (i) { return i !== r.id; })).slice(0, 5))); } catch (e) { /* no storage: nothing is remembered */ }
      r.go();
    } } }, [el('span', { class: 'row-say' }, [lead ? el('b', { text: lead + ' ' }) : null, r.title]), el('span', { class: 'row-meta', text: meta })]);
  }
  function findHead(text, n) { return el('h3', {}, [text, n === undefined ? null : el('span', { class: 'count', text: String(n) })]); }
  function elsewhere(none) { /* what this page does not hold, and where it is: a sentence when nothing was found, one line otherwise */
    var links = Array.prototype.filter.call($('nav').querySelectorAll('a'), function (a) { return /open loops|annals/i.test(a.textContent); });
    if (!links.length) return null;
    var box = el('p', { class: 'find-else' }, [none ? 'Open loops and published documents are not on this page:' : 'Not searched here:']);
    links.forEach(function (a) { var to = el('a', { href: a.href, target: '_top', text: a.textContent }); to.insertAdjacentHTML('beforeend', CHEVRON); box.appendChild(to); });
    return box;
  }
  function drawFindEmpty(list) { /* nothing typed: what must not be missed first, then what waits, then where one was */
    if (APPROVALS_ON) {
      var waits = apLiveRecs();
      list.appendChild(findHead(WORD.label, AP.state === 'ok' ? waits.length : undefined));
      if (AP.state !== 'ok') list.appendChild(el('button', { class: 'row find-row', type: 'button', on: { click: function () { goLens('approvals'); } } }, [el('span', { class: 'row-say', text: AP.state === 'failed' ? 'Could not check for approvals: ' + AP.error + '.' : 'Checking for approvals…' })]));
      else if (!waits.length) list.appendChild(el('p', { class: 'find-none', text: 'No approvals waiting.' }));
      else waits.forEach(function (r) { list.appendChild(findRow(r)); });
    }
    var mine = FIND.recs.filter(function (r) { return r.kind === 'ask'; });
    if (mine.length) {
      list.appendChild(findHead('Needs you', mine.length));
      asks().slice(0, 3).forEach(function (n) { var r = FIND.recs.filter(function (x) { return x.id === n.id; })[0]; if (r) list.appendChild(findRow(r)); });
      if (mine.length > 3) list.appendChild(more('All ' + mine.length + ' asks', ANSWERS ? 'asks' : 'all'));
    }
    var seen = recall().map(function (id) { return FIND.recs.concat(liveRecs()).filter(function (r) { return r.id === id; })[0]; }).filter(Boolean);
    if (seen.length) { list.appendChild(findHead('Recently opened')); seen.forEach(function (r) { list.appendChild(findRow(r)); }); }
    list.appendChild(findHead('Go to'));
    FIND.recs.filter(function (r) { return r.kind === 'go' && r.id.indexOf('lens:') === 0; }).forEach(function (r) { list.appendChild(findRow(r)); });
  }
  function drawFind() {
    var list = $('find-list'), bar = $('find-chips'), q = S.find || '', found = findAll(q), p = found.p;
    var any = p.words.length || p.since || FIND.needs || FIND.kind, cap = WIDE.matches ? 5 : 3;
    list.textContent = ''; bar.textContent = ''; FIND.first = null;
    function chipOf(text, n, on, pick) {
      return el('button', { type: 'button', class: 'pick', 'aria-pressed': String(!!on), on: { click: function () { press(this); pick(); drawFind(); } } }, [text, n === null ? null : el('span', { class: 'n', text: String(n) })]);
    }
    if (p.says) bar.appendChild(el('button', { type: 'button', class: 'pick', 'aria-pressed': 'true', 'aria-label': 'Remove the time: ' + p.says, text: p.says + ' ×', on: { click: function () {
      S.find = (S.find || '').split(/\s+/).filter(function (w) { return p.terms.indexOf(low(w)) < 0; }).join(' ');
      $('find-q').value = S.find; writeHash(); drawFind();
    } } }));
    if (any) {
      var open = found.hits.filter(function (h) { return h.r.open; }).length;
      if (FIND.needs || (open && open < found.hits.length)) bar.appendChild(chipOf('Needs you', FIND.needs ? null : open, FIND.needs, function () { FIND.needs = !FIND.needs; }));
      FIND_KINDS.forEach(function (k) {
        var n = found.hits.filter(function (h) { return h.r.kind === k[0]; }).length;
        if (n || FIND.kind === k[0]) bar.appendChild(chipOf(k[1], n, FIND.kind === k[0], function () { FIND.kind = FIND.kind === k[0] ? '' : k[0]; }));
      });
    }
    bar.hidden = !bar.children.length;
    if (!any) return drawFindEmpty(list);
    var hits = FIND.kind ? found.hits.filter(function (h) { return h.r.kind === FIND.kind; }) : found.hits;
    if (!hits.length) {
      list.appendChild(el('p', { class: 'find-none', role: 'status', text: 'Nothing on this page matches' + (p.words.length ? ' “' + p.words.join(' ') + '”' : '') + (p.says ? ' from ' + p.says + ' (places and pages carry no time)' : '') + '.' }));
    } else {
      /* one word that is an id, or the start of exactly one: that item, and Enter opens it */
      var exact = p.words.length === 1 ? hits.filter(function (h) { return h.tier <= 1; }) : [];
      var top = exact.length === 1 ? exact[0] : null;
      FIND.first = top ? top.r : hits.length === 1 ? hits[0].r : null;
      if (top) list.appendChild(findRow(top.r, 'Go to'));
      var rest = top ? hits.filter(function (h) { return h !== top; }) : hits, kinds = uniq(rest.map(function (h) { return h.r.kind; }));
      if (kinds.length <= 1 || FIND.kind) {
        rest.slice(0, 60).forEach(function (h) { list.appendChild(findRow(h.r)); });
        if (rest.length > 60) list.appendChild(el('p', { class: 'find-none', text: (rest.length - 60) + ' more: type another word to narrow them.' }));
      } else FIND_KINDS.forEach(function (k) {
        var of = rest.filter(function (h) { return h.r.kind === k[0]; });
        if (!of.length) return;
        list.appendChild(findHead(k[1], of.length));
        of.slice(0, cap).forEach(function (h) { list.appendChild(findRow(h.r)); });
        if (of.length > cap) list.appendChild(el('button', { class: 'to-all', type: 'button', text: 'Show all ' + of.length, on: { click: function () { FIND.kind = k[0]; drawFind(); $('find-list').scrollTop = 0; } } }));
      });
    }
    var other = elsewhere(!hits.length);
    if (other) list.appendChild(other);
  }
  function fitFind() { /* on a phone the list ends where the keyboard begins */
    var box = $('finder'), vv = window.visualViewport;
    if (box.hidden) return;
    if (WIDE.matches || !vv) { box.style.height = ''; box.style.top = ''; return; }
    box.style.height = vv.height + 'px'; box.style.top = vv.offsetTop + 'px';
  }
  function showFind(focus) {
    var box = $('finder'), field = $('find-q');
    if (box.hidden) { FIND.from = document.activeElement; box.hidden = false; $('find-shade').hidden = !WIDE.matches; document.body.classList.add('finding'); fitFind(); }
    if (field.value !== (S.find || '')) field.value = S.find || '';
    if (focus) field.focus(); /* inside the tap or key that opened it: a phone raises its keyboard only then */
    drawFind();
  }
  function hideFind() {
    var box = $('finder');
    if (box.hidden) return;
    box.hidden = true; $('find-shade').hidden = true; document.body.classList.remove('finding');
    if (FIND.from && FIND.from.focus && document.contains(FIND.from)) FIND.from.focus({ preventScroll: true });
    FIND.from = null;
  }
  function openFind() {
    if (S.find !== null) { $('find-q').focus(); $('find-q').select(); return; } /* already open (one came back to it): the key or tap puts the cursor in it */
    S.find = ''; FIND.kind = ''; FIND.needs = false; FIND.pushed = writeHash('pane'); showFind(true);
  }
  function closeFind() {
    if (S.find === null) return;
    if (findLater !== null) { clearTimeout(findLater); findLater = null; }
    if (FIND.pushed) { FIND.pushed = false; try { history.back(); return; } catch (e) { /* fall through */ } }
    leaveFind(); writeHash();
  }

  /* ---------- controls ---------- */
  function chips(into, items, current, pick) {
    into.textContent = '';
    items.forEach(function (it) {
      into.appendChild(el('button', { type: 'button', class: 'pick', 'aria-pressed': String(it[0] === current), title: it[2] || '', text: it[1], on: { click: function () { press(this); pick(it[0]); } } }));
    });
  }
  function layers() {
    var box = $('layers-body');
    box.textContent = '';
    var about = VIEWS.filter(function (v) { return v[0] === S.view; })[0];
    if (about) box.appendChild(el('p', { class: 'note', text: about[1] + ': ' + about[2] }));
    box.appendChild(el('h4', { text: 'How much' }));
    var how = el('div', { class: 'picks' });
    chips(how, [['key', 'Important'], ['more', 'More'], ['all', 'Everything']], S.show, function (v) { S.show = v; expanded.clear(); writeHash(); render(); });
    box.appendChild(how);
    box.appendChild(el('h4', { text: 'Derived links' }));
    DERIVED.forEach(function (t) {
      var id = 'on-' + t, input = el('input', { type: 'checkbox', id: id, on: { change: function () { S.on = S.on.filter(function (x) { return x !== t; }); if (this.checked) S.on.push(t); if (S.view === 'all') S.view = 'free'; writeHash(); render(); } } });
      input.checked = S.on.indexOf(t) >= 0;
      box.appendChild(el('label', { class: 'check', for: id }, [input, el('span', {}, [el('b', { text: t.replace(/_/g, ' ') }), ' ', LINK_TYPES[t].says])]));
    });
    var refs = el('input', { type: 'checkbox', id: 'on-refs', on: { change: function () { S.refs = this.checked; writeHash(); render(); } } });
    refs.checked = S.refs;
    box.appendChild(el('label', { class: 'check', for: 'on-refs' }, [refs, el('span', {}, [el('b', { text: 'references' }), ' issues, pull requests and pages, two links out, when a node is in focus'])]));
    box.appendChild(el('h4', { text: 'Reading the map' }));
    [['dot needs', 'needs you (a ring: a decision)'], ['dot working', 'working'], ['dot closable', 'can be closed'], ['dot quiet', 'quiet'], ['dot repo', 'a repository or folder'], ['line solid', 'recorded'], ['line dashed', 'seen, not recorded'], ['line dotted', 'derived by a rule']].forEach(function (k) {
      box.appendChild(el('p', { class: 'key' }, [el('span', { class: k[0] }), k[1]]));
    });
  }
  /* ---------- one session's log (log.js): a place of its own, opened from its details ---------- */
  var LOG = null;
  function logName(id) { return id && CFG.logs && Object.prototype.hasOwnProperty.call(CFG.logs.names, id) ? CFG.logs.names[id] : ''; }
  function openLog(id) { leaveFind(); hideSheet(); sheetPushed = false; S.sel = ''; S.log = id; S.kinds = S.oldest = ''; S.lens = 'log'; writeHash(true); render(); window.scrollTo(0, 0); }
  function drawLog() {
    if (!LOG) LOG = cnLog({ el: el, prose: prose, plain: plain, copy: copyText, draw: drawn }, { into: $('log'), href: CFG.logs.href,
      go: function (p, push) { S.kinds = p.only.join(','); S.oldest = p.oldest ? '1' : ''; writeHash(push); render(); },
      back: function () { if (depth() > 0) history.back(); else { S.lens = OPENS_ON; S.log = S.kinds = S.oldest = ''; writeHash(); render(); } } });
    LOG.show({ id: S.log, name: logName(S.log), label: N.has(S.log) ? label(S.log) : '', url: ((N.get(S.log) || {}).data || {}).url || '', only: S.kinds ? S.kinds.split(',') : [], oldest: !!S.oldest });
  }
  function render() {
    document.body.setAttribute('data-lens', S.lens);
    if (inSessions()) lastForm = S.lens;
    chips($('lenses'), [['inbox', 'Inbox'], ['sessions', 'Sessions']], inSessions() ? 'sessions' : S.lens, pickLens);
    var forms = $('forms'); forms.textContent = ''; forms.appendChild(formsSwitch());
    if (APPROVALS_ON) { /* first among them, and the only one with a filled count */
      $('lenses').insertBefore(el('button', { type: 'button', class: 'pick', id: 'lens-approvals', 'aria-pressed': String(S.lens === 'approvals'), on: { click: function () { press(this); pickLens('approvals'); } } }, [WORD.label, el('span', { class: 'badge', id: 'ap-badge', hidden: '' })]), $('lenses').firstChild);
      apBadge();
    }
    if (PILE_ON) { /* after Sessions: the owner's own captures, with a plain count (Approvals keeps the only filled badge) */
      var pa = el('a', { class: 'pick to-app', id: 'lens-pile', href: CFG.pile.app, target: '_top', title: 'Open the Pile app' }, ['Pile', el('span', { class: 'n', id: 'pile-n', hidden: '' })]);
      pa.addEventListener('click', function (e) { if (e.metaKey || e.ctrlKey || e.shiftKey || e.button) { pa.href = pileAddress(''); return; } e.preventDefault(); press(pa); toPile(''); }); /* with the way back to here */
      pa.addEventListener('pointerenter', function () { pa.href = pileAddress(''); });
      $('lenses').appendChild(pa);
      plBadge();
    }
    lensSight();
    var views = VIEWS.slice();
    if (S.view === 'focus') views = [['back', '‹ Back', 'Back to the view before'], ['focus', S.focus ? 'Focus on ' + label(S.focus) : 'Around you', '']];
    chips($('views'), views, S.view, function (v) { if (v === 'back') { if (focusPushed) { focusPushed = false; history.back(); return; } v = 'all'; } S.view = v; if (v !== 'focus') S.focus = ''; writeHash(); render(); });
    viewFades();
    if (S.lens !== 'inbox') { $('boxes').hidden = true; PICK = null; picking(); } /* the inbox shows its own, when it has two lanes */
    sentence();
    layers();
    if (S.find !== null) showFind(false); else hideFind();
    if (S.lens !== 'log' && LOG) LOG.hide();
    if (S.lens === 'approvals') drawApprovals();
    else if (S.lens === 'log') drawLog();
    else if (S.lens === 'inbox') drawInbox();
    else { /* Sessions: the same strip and switch over either form (#332) */
      strip();
      if (S.lens === 'map') drawMap(); else drawBoard();
    }
  }

  /* ---------- wiring ---------- */
  $('sheet-close').addEventListener('click', closeSheet);
  /* ---------- is there a newer snapshot? The page asks only its own address ---------- */
  var HTTP = /^https?:$/.test(location.protocol) && !!window.fetch;
  var MINE = Date.parse(document.lastModified) || 0; /* when the copy being shown was written, as its server said */
  function latest() { /* when the copy now at this address was written; fails where that cannot be learned */
    var stop = window.AbortController ? new AbortController() : null;
    return fetch(location.href.split('#')[0], { cache: 'no-store', credentials: 'same-origin', signal: stop ? stop.signal : undefined }).then(function (r) {
      var when = Date.parse(r.headers.get('Last-Modified') || '');
      if (stop) stop.abort(); /* the headers are all that was wanted */
      if (!r.ok || !when) throw new Error(String(r.status));
      return when;
    });
  }
  function load() { /* the newer copy, at the same view and the same place on the page */
    try { sessionStorage.setItem('crowsnest:relations:y', String(window.scrollY)); } catch (e) { /* no storage here: the reload still happens */ }
    location.reload();
  }
  $('fresh').addEventListener('click', function () {
    var pill = this;
    if (pill.hasAttribute('data-pending')) return;
    pill.setAttribute('data-pending', ''); pill.setAttribute('aria-busy', 'true'); pill.textContent = FRESH.newer ? 'Loading…' : 'Checking…';
    if (FRESH.newer || !HTTP || !MINE) return load();
    latest().then(function (when) {
      if (when - MINE >= 1000) return load();
      pill.removeAttribute('data-pending'); pill.removeAttribute('aria-busy');
      FRESH.checked = new Date(); /* nothing newer exists: say so, and do not pretend to reload */
      tickAge();
    }, load); /* could not ask (signed out, offline): reload and let the page say what happened */
  });
  function watchForNewer() {
    if (!HTTP || !MINE || FRESH.newer || document.visibilityState === 'hidden') return;
    latest().then(function (when) { if (when - MINE >= 1000) { FRESH.newer = true; tickAge(); } }, function () { /* asked again in a minute */ });
  }
  setInterval(watchForNewer, 60000);
  document.addEventListener('visibilitychange', watchForNewer);
  try {
    var kept = sessionStorage.getItem('crowsnest:relations:y');
    sessionStorage.removeItem('crowsnest:relations:y');
    if (kept) setTimeout(function () { window.scrollTo(0, Number(kept) || 0); }, 0);
  } catch (e) { /* no storage */ }
  $('explore').addEventListener('click', function () { press(this); explore(true); });
  function zoomBy(k) { if (cy) cy.animate({ zoom: { level: cy.zoom() * k, renderedPosition: { x: $('cy').clientWidth / 2, y: $('cy').clientHeight / 2 } } }, { duration: 160 }); }
  $('zoom-in').addEventListener('click', function () { press(this); zoomBy(1.4); });
  $('zoom-out').addEventListener('click', function () { press(this); zoomBy(1 / 1.4); });
  $('only-chip').addEventListener('click', function () { showOnly(''); $('fit').focus(); });
  $('explore-close').addEventListener('click', function () { press(this); explore(false); });
  /* A tap on the picture goes to the mark under it; a swipe never reaches the map at all. */
  $('touch').addEventListener('click', function (ev) {
    if (!cy) return;
    var box = $('cy').getBoundingClientRect(), near = hit(ev.clientX - box.left, ev.clientY - box.top);
    if (near) select(near); else closeSheet();
  });
  if (WIDE.addEventListener) WIDE.addEventListener('change', function () { if (WIDE.matches && exploring()) { explore(false, true); writeHash(); } if (S.lens === 'map') drawMap(); });
  ROOM.forEach(function (r) { if (r.in.addEventListener) r.in.addEventListener('change', relist); });
  function relist() { /* more asks, or fewer; not while something in the list is open or held */
    var into = $('inbox');
    if (S.lens !== 'inbox' || S.box !== 'all' || PICK || document.querySelector('dialog[open]') || into.contains(document.activeElement) || into.querySelector('details[open]')) return;
    drawInbox();
  }
  $('layers-open').addEventListener('click', function () { press(this); layersOpen($('layers').hidden); });
  $('layers-close').addEventListener('click', function () { layersOpen(false); });
  $('backdrop').addEventListener('click', function () { if (!$('layers').hidden) layersOpen(false); else closeSheet(); });
  $('fit').addEventListener('click', function () { press(this); fit(); });
  $('nav-open').addEventListener('click', function () { press(this); this.setAttribute('aria-expanded', String($('nav').classList.toggle('open'))); });
  $('find-open').addEventListener('click', function () { press(this); openFind(); });
  $('find-close').addEventListener('click', closeFind);
  $('find-shade').addEventListener('click', closeFind);
  $('find-q').addEventListener('input', function () { /* typing replaces the entry, a moment after the last key: Back does not step through half-typed words */
    S.find = this.value; drawFind();
    if (findLater !== null) clearTimeout(findLater);
    findLater = setTimeout(function () { findLater = null; if (S.find !== null) writeHash(); }, 250);
  });
  $('find-q').addEventListener('keydown', function (ev) {
    if (ev.key !== 'Enter' || ev.isComposing) return;
    ev.preventDefault();
    if (FIND.first) FIND.first.go(); else this.blur(); /* several match: none is guessed; the keyboard gets out of the list's way */
  });
  if (window.visualViewport) { window.visualViewport.addEventListener('resize', fitFind); window.visualViewport.addEventListener('scroll', fitFind); }
  document.addEventListener('keydown', function (ev) {
    var typing = /^(input|textarea|select)$/i.test((ev.target && ev.target.tagName) || '') || (ev.target && ev.target.isContentEditable);
    if ((ev.key === 'k' || ev.key === 'K') && (ev.metaKey || ev.ctrlKey) && !ev.altKey) { ev.preventDefault(); openFind(); }
    else if (ev.key === '/' && !typing && !ev.metaKey && !ev.ctrlKey && !ev.altKey) { ev.preventDefault(); openFind(); }
  });
  document.addEventListener('keydown', function (ev) { if (ev.key !== 'Escape' || ev.defaultPrevented) return; /* a menu that closed on it has used it */ if (S.find !== null) closeFind(); else if (!$('layers').hidden) layersOpen(false); else if (!$('sheet').hidden) closeSheet(); else if (PICK && !document.querySelector('dialog[open]')) $('pick-off').click(); else if (exploring()) explore(false); });
  var lastWidth = 0, lastWindow = window.innerWidth;
  function refit() {
    var w = $('cy').clientWidth;
    if (!cy || S.lens !== 'map' || !w || w === lastWidth) return;
    lastWidth = w;
    if (window.innerWidth === lastWindow) { /* a pane opened or closed: same drawing, same zoom */
      cy.resize();
      if (WIDE.matches && fitted && w > fitted.w && asFitted()) { fit(true); return; } /* fitted beside the details, and not moved since: it has their room now */
      var on = cy.$('node:selected');
      if (on.length) { /* a node the sheet now covers is brought back into view */
        var b = on.renderedBoundingBox(), room = cy.width(), pad = 16;
        if (b.x2 > room - pad || b.x1 < pad) cy.panBy({ x: b.x2 > room - pad ? room - pad - b.x2 : pad - b.x1, y: 0 });
      }
      return;
    }
    lastWindow = window.innerWidth;
    drawMap();
  }
  if (window.ResizeObserver) new ResizeObserver(refit).observe($('cy')); else window.addEventListener('resize', refit);
  if (window.matchMedia) { var dark = window.matchMedia('(prefers-color-scheme: dark)'); var restyle = function () { if (cy) cy.style(style()); }; if (dark.addEventListener) dark.addEventListener('change', restyle); }
  readHash();
  if (history.state && typeof history.state.at === 'number') here = history.state; else stamp({ at: 0 });
  tellAround(); /* the address bar says where this opened */
  apStart();
  plStart();
  if (S.explore && S.lens === 'map' && !WIDE.matches) document.body.classList.add('exploring'); else S.explore = '';
  tickAge();
  setInterval(tickAge, 30000);
  render();
  if (S.sel) { sheetFor(S.sel); if (cy && cy.getElementById(S.sel).length) cy.getElementById(S.sel).select(); }
  openAsked();
})();
