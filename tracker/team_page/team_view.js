(function () {
  "use strict";
  var DAY = 86400000;

  function esc(value) {
    return String(value == null ? "" : value).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function parse(text) {
    var m = /^(\d{4})-(\d{2})-(\d{2})/.exec(text || "");
    return m ? Date.UTC(+m[1], +m[2] - 1, +m[3]) : null;
  }
  function fmt(ms) {
    var d = new Date(ms);
    return (d.getUTCMonth() + 1) + "/" + d.getUTCDate();
  }
  function ident(p) {
    return (p.so || []).concat(p.qte || []).join(", ") || p.project_no || p.key;
  }

  function rowsFrom(statuses) {
    var rows = [];
    statuses.forEach(function (person) {
      (person.projects || []).forEach(function (p) {
        var copy = {};
        for (var k in p) copy[k] = p[k];
        copy.ae = person.name || "";
        copy.generated = person.generated || "";
        rows.push(copy);
      });
    });
    var owned = {};
    rows.forEach(function (r) { owned[r.key + "|" + r.ae.toLowerCase()] = 1; });
    return rows.filter(function (r) {
      return !(r.reassigned_to && owned[r.key + "|" + String(r.reassigned_to).toLowerCase()]);
    });
  }

  function options(values, label) {
    return '<option value="">All ' + esc(label) + "</option>" + values.map(function (v) {
      return '<option value="' + esc(v) + '">' + esc(v) + "</option>";
    }).join("");
  }

  function uniq(list) {
    var seen = {}, out = [];
    list.forEach(function (v) { if (v && !seen[v]) { seen[v] = 1; out.push(v); } });
    return out.sort();
  }

  var GROUPS = [
    ["design", "Design / prep"],
    ["fab", "Lead time / fab"],
    ["test", "Testing"],
    ["ship", "Ship / install"],
    ["close", "Close out"]
  ];

  function group(name) {
    var n = String(name || "").toLowerCase();
    if (/close ?out/.test(n)) return "close";
    if (/test plan|review|prints|\bbom\b|\bko\b|kick|prefab/.test(n)) return "design";
    if (/lead time|\botp\b|assembl|\bfab/.test(n)) return "fab";
    if (/test|workflow|method|operator/.test(n)) return "test";
    if (/pack|ship|install|iq\/?oq|\bsat\b|hand ?off|on site|set up|need-by/.test(n)) return "ship";
    return "design";
  }

  function phasesOf(r) {
    return (r.phases || []).filter(function (p) { return parse(p.start) || parse(p.finish); });
  }

  function involves(phase, name) {
    var who = String(name || "").toLowerCase();
    return !!who && (phase.people || []).some(function (p) { return String(p).toLowerCase() === who; });
  }

  function legend(view) {
    return '<div class="tv-legend">' + GROUPS.map(function (g) {
      return '<span><i class="tv-sw tv-g-' + g[0] + '"></i>' + esc(g[1]) + "</span>";
    }).join("") +
      '<span><i class="tv-sw tv-g-design tv-open"></i>Lighter = not finished</span>' +
      '<span><i class="tv-sw tv-plain tv-overdue"></i>Red outline = past due, not finished</span>' +
      '<span><i class="tv-dia tv-g-ship"></i>One-day milestone</span>' +
      '<span><i class="tv-dia tv-other"></i>Date with no one assigned</span>' +
      (view.phases === "all" ? '<span><i class="tv-sw tv-other"></i>Someone else\'s phase (not the AE)</span>' : "") +
      '<span><i class="tv-sw tv-plain"></i>No MS Project schedule (checklist dates)</span>' +
      '<span><i class="tv-sw tv-todaysw"></i>Today</span>' +
      '<span class="tv-muted">Click a project to show its phases.</span></div>';
  }

  function addMonths(ms, n) {
    var d = new Date(ms);
    return Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + n, d.getUTCDate());
  }

  var VIEW_KEY = "tv-gantt-view";
  var WINDOWS = [["3", "Next 3 months"], ["6", "Next 6 months"], ["12", "Next 12 months"], ["past3", "Last 3 months"], ["all", "All dates"], ["custom", "Custom"]];

  function loadView() {
    var view = { phases: "ae", win: "3", shift: 0, from: "", to: "" };
    try {
      var saved = JSON.parse(window.localStorage.getItem(VIEW_KEY) || "{}");
      for (var k in view) if (saved[k] != null) view[k] = saved[k];
    } catch (e) {}
    view.shift = 0;
    return view;
  }

  function saveView(view) {
    try { window.localStorage.setItem(VIEW_KEY, JSON.stringify({ phases: view.phases, win: view.win, from: view.from, to: view.to })); } catch (e) {}
  }

  function controls(view) {
    return '<div class="tv-gctl">' +
      '<label>Phases <select data-tv-view="phases"><option value="ae"' + (view.phases === "ae" ? " selected" : "") + '>AE only</option>' +
      '<option value="all"' + (view.phases === "all" ? " selected" : "") + ">All</option></select></label> " +
      '<label>Window <select data-tv-view="win">' + WINDOWS.map(function (w) {
        return '<option value="' + w[0] + '"' + (view.win === w[0] ? " selected" : "") + ">" + esc(w[1]) + "</option>";
      }).join("") + "</select></label> " +
      '<span data-tv-custom' + (view.win === "custom" ? "" : " hidden") + '><input type="date" data-tv-view="from" value="' + esc(view.from) + '"> to ' +
      '<input type="date" data-tv-view="to" value="' + esc(view.to) + '"></span> ' +
      '<button type="button" class="btn small" data-tv-shift="-1" title="One month earlier">&#9664;</button>' +
      '<button type="button" class="btn small" data-tv-shift="1" title="One month later">&#9654;</button>' +
      '<button type="button" class="btn small ghost" data-tv-shift="0" title="Back to today">Today</button></div>';
  }

  function windowOf(view, today, dated) {
    var lo, hi;
    if (view.win === "all") {
      dated.forEach(function (r) {
        var span = spanOf(r);
        if (span[0] && (!lo || span[0] < lo)) lo = span[0];
        if (span[1] && (!hi || span[1] > hi)) hi = span[1];
      });
      lo = lo || today - 30 * DAY;
      hi = Math.max(hi || today, lo + 30 * DAY);
      return [lo - 7 * DAY, hi + 7 * DAY];
    }
    if (view.win === "past3") { lo = today - 90 * DAY; hi = today + 14 * DAY; }
    else if (view.win === "custom" && parse(view.from) && parse(view.to) && parse(view.to) > parse(view.from)) { lo = parse(view.from); hi = parse(view.to); }
    else { lo = today - 14 * DAY; hi = addMonths(lo, +view.win || 3); }
    return [addMonths(lo, view.shift), addMonths(hi, view.shift)];
  }

  function spanOf(r) {
    var s = parse(r.start), f = parse(r.finish);
    phasesOf(r).forEach(function (p) {
      var ps = parse(p.start) || parse(p.finish), pf = parse(p.finish) || ps;
      if (ps && (!s || ps < s)) s = ps;
      if (pf && (!f || pf > f)) f = pf;
    });
    return [s || f, f || s];
  }

  function visiblePhases(r, view) {
    return phasesOf(r).filter(function (p) {
      if (view.phases === "all" || involves(p, r.ae)) return true;
      var s = parse(p.start) || parse(p.finish), f = parse(p.finish) || s;
      return !(p.people || []).length && s === f;
    });
  }

  function segment(p, pct, today, ae, lo, hi) {
    var s = parse(p.start) || parse(p.finish), f = parse(p.finish) || s;
    if (lo != null && (f < lo || s > hi)) return "";
    var done = (+p.pct || 0) >= 100;
    var other = ae != null && !involves(p, ae);
    var cls = (other ? "tv-other" : "tv-g-" + group(p.name)) + (done ? "" : " tv-open") + (!done && !other && f < today ? " tv-overdue" : "");
    var title = esc(p.name + ": " + (p.start || "?") + " to " + (p.finish || "?") + " (" + (+p.pct || 0) + "% done)" +
      ((p.people || []).length ? " - " + p.people.join(", ") : ""));
    if (s === f) return '<span class="tv-dia ' + cls + '" style="left:' + pct(s) + '%" title="' + title + '"></span>';
    var left = pct(s);
    return '<span class="tv-bar ' + cls + '" style="left:' + left + "%;width:" + Math.max(0.4, pct(f) - left) + '%" title="' + title + '"></span>';
  }

  function gantt(rows, today, opts, expanded, view) {
    var all = rows.filter(function (r) { return parse(r.start) || parse(r.finish) || phasesOf(r).length; });
    var undated = rows.filter(function (r) { return all.indexOf(r) < 0; });
    var none = undated.length ? '<details class="tv-nodates"><summary>No dates (' + undated.length + ")</summary><ul>" + undated.map(function (r) {
      return "<li><b>" + esc(r.customer || r.name) + "</b> " + esc(ident(r)) + ' <span class="tv-muted">' + esc(r.ae) + "</span></li>";
    }).join("") + "</ul></details>" : "";
    if (!all.length) return '<p class="tv-muted">No project has start or finish dates yet.</p>' + none;
    var win = windowOf(view, today, all), lo = win[0], hi = win[1];
    var dated = all.filter(function (r) { var s = spanOf(r); return s[1] >= lo && s[0] <= hi; });
    var outside = all.length - dated.length;
    var span = hi - lo || DAY;
    function pct(ms) { return Math.max(0, Math.min(100, (ms - lo) / span * 100)); }
    var ticks = "", d, t;
    if (span <= 100 * DAY) {
      for (t = lo + ((8 - new Date(lo).getUTCDay()) % 7) * DAY; t <= hi; t += 7 * DAY) {
        ticks += '<span class="tv-tick" style="left:' + pct(t) + '%">' + fmt(t) + "</span>";
      }
    } else {
      for (t = lo - (new Date(lo).getUTCDate() - 1) * DAY; t <= hi; ) {
        d = new Date(t);
        if (t >= lo) ticks += '<span class="tv-tick" style="left:' + pct(t) + '%">' + (d.getUTCMonth() + 1) + "/" + d.getUTCFullYear().toString().slice(2) + "</span>";
        t = Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + 1, 1);
      }
    }
    var range = '<div class="tv-muted tv-range">' + esc(fmt(lo) + "/" + new Date(lo).getUTCFullYear()) + " to " + esc(fmt(hi) + "/" + new Date(hi).getUTCFullYear()) +
      (outside ? " &middot; " + outside + " project" + (outside === 1 ? "" : "s") + " outside this window" : "") + "</div>";
    var showToday = today >= lo && today <= hi;
    var body = dated.sort(function (a, b) {
      return (a.ae + a.finish).localeCompare(b.ae + b.finish);
    }).map(function (r) {
      var today_ = showToday ? '<span class="tv-today" style="left:' + pct(today) + '%"></span>' : "";
      var phases = visiblePhases(r, view);
      var scheduled = phasesOf(r).length > 0;
      var id = r.key + "|" + r.ae;
      var open = scheduled && expanded[id];
      var bars;
      if (scheduled) {
        var mineAny = phases.some(function (p) { return involves(p, r.ae); });
        bars = phases.map(function (p) { return segment(p, pct, today, r.ae, lo, hi); }).join("");
        if (view.phases === "ae" && !mineAny) {
          var sp = spanOf(r), l0 = pct(sp[0]);
          bars = '<span class="tv-bar tv-other tv-open" style="left:' + l0 + "%;width:" + Math.max(0.8, pct(sp[1]) - l0) + '%" title="' +
            esc("No phase names " + r.ae + " in the MS Project schedule; schedule span " + (r.start || "?") + " to " + (r.finish || "?")) + '"></span>' + bars;
        }
      } else {
        var s = parse(r.start) || parse(r.finish), f = parse(r.finish) || s;
        var left = pct(s), width = Math.max(0.8, pct(f) - left);
        var title = esc(r.customer + " " + ident(r) + ": " + (r.start || "?") + " to " + (r.finish || "?") + " (checklist dates" +
          ((r.overdue || []).length ? ", " + r.overdue.length + " overdue task(s)" : "") + ")");
        bars = '<span class="tv-bar tv-plain' + ((r.overdue || []).length ? " tv-overdue" : "") + '" style="left:' + left + "%;width:" + width + '%" title="' + title + '"></span>';
      }
      var action = "";
      if (opts.reassign) {
        action = '<button type="button" class="btn small" data-action="team-reassign" data-key="' + esc(r.key) + '" data-from="' + esc(r.ae) + '" data-label="' + esc(r.customer + " " + ident(r)) + '">Reassign</button>';
      }
      var head = '<div class="tv-row' + (scheduled ? " tv-expandable" : "") + '"' + (scheduled ? ' data-tv-expand="' + esc(id) + '"' : "") + '><div class="tv-label" title="' + esc(r.name) + '">' +
        (scheduled ? '<span class="tv-caret">' + (open ? "&#9662;" : "&#9656;") + "</span> " : "") + "<b>" + esc(r.customer || r.name) + "</b> " + esc(ident(r)) +
        '<span class="tv-muted"> ' + esc(r.ae) + (r.pm ? " / PM " + esc(r.pm) : "") + (r.level ? " / " + esc(r.level) : "") + "</span>" +
        (r.reassigned_to ? ' <span class="tv-flag">to ' + esc(r.reassigned_to) + "</span>" : "") + action + "</div>" +
        '<div class="tv-track">' + today_ + bars + "</div></div>";
      if (!open) return head;
      if (!phases.length) return head + '<div class="tv-row tv-phase"><div class="tv-label tv-muted">No phase names ' + esc(r.ae) + '; switch Phases to All</div><div class="tv-track"></div></div>';
      return head + phases.map(function (p) {
        var mine = involves(p, r.ae);
        return '<div class="tv-row tv-phase' + (mine ? " tv-mine" : " tv-notmine") + '"><div class="tv-label" title="' + esc(p.name) + '">' + esc(p.name) +
          ((p.people || []).length ? '<span class="tv-muted"> ' + esc(p.people.join(", ")) + "</span>" : "") +
          ' <span class="tv-muted">' + (+p.pct || 0) + "%</span></div>" +
          '<div class="tv-track">' + today_ + segment(p, pct, today, r.ae, lo, hi) + "</div></div>";
      }).join("");
    }).join("");
    var table = dated.length ? '<div class="tv-gantt"><div class="tv-row tv-head"><div class="tv-label">' + dated.length + ' projects</div><div class="tv-track">' + ticks + "</div></div>" + body + "</div>"
      : '<p class="tv-muted">No project has dates in this window.</p>';
    return legend(view) + range + table + none;
  }

  function atRisk(late) {
    function oldest(r) {
      return r.overdue.map(function (t) { return t.due || "9999"; }).sort()[0];
    }
    function date(text) {
      var m = /^(\d{4})-(\d{2})-(\d{2})/.exec(text || "");
      return m ? +m[2] + "/" + +m[3] + "/" + m[1].slice(2) : (text || "no date");
    }
    var sorted = late.slice().sort(function (a, b) { return oldest(a).localeCompare(oldest(b)); });
    return sorted.length ? '<ul class="tv-risk">' + sorted.map(function (r) {
      var tasks = r.overdue.slice().sort(function (a, b) { return String(a.due || "").localeCompare(String(b.due || "")); });
      return "<li><b>" + esc(r.customer) + " " + esc(ident(r)) + "</b> " + '<span class="tv-muted">(' + esc(r.ae) + ")</span><ul>" + tasks.map(function (t) {
        return "<li><b>" + esc(date(t.due)) + ":</b> " + esc(t.title) + "</li>";
      }).join("") + "</ul></li>";
    }).join("") + "</ul>" : '<p class="tv-muted">Nothing overdue.</p>';
  }

  function asOf(generated) {
    var text = esc((generated || "").slice(0, 16).replace("T", " "));
    var when = Date.parse(generated || "");
    if (!isNaN(when) && Date.now() - when > 86400000) {
      return '<span class="tv-stale" title="This engineer\'s hub has not finished a refresh for over a day">stale since ' + text + "</span>";
    }
    return text;
  }

  function workload(rows, statuses) {
    return "<table class=\"tv-table\"><tr><th>Engineer</th><th>Projects</th><th>Overdue tasks</th><th>Data as of</th></tr>" +
      statuses.map(function (s) {
        var mine = rows.filter(function (r) { return r.ae === s.name; });
        var over = mine.reduce(function (n, r) { return n + (r.overdue || []).length; }, 0);
        return "<tr><td>" + esc(s.name) + (s.role ? " (" + esc(s.role) + ")" : "") + "</td><td>" + mine.length + "</td><td>" + over + "</td><td>" +
          (s.missing ? "not published yet" : asOf(s.generated)) + "</td></tr>";
      }).join("") + "</table>";
  }

  function fold(name, title) {
    var closed = false;
    try { closed = window.localStorage.getItem("tv-fold:" + name) === "closed"; } catch (e) {}
    return '<details class="tv-fold" data-tv-fold="' + name + '"' + (closed ? "" : " open") + '><summary><h3>' + esc(title) +
      ' <span data-tv="' + name + '-count"></span></h3></summary><div data-tv="' + name + '"></div></details>';
  }

  function render(root, data) {
    var statuses = data.statuses || [];
    var all = rowsFrom(statuses);
    var today = parse(data.today) || Date.UTC(new Date().getFullYear(), new Date().getMonth(), new Date().getDate());
    root.innerHTML = '<div class="tv-filters">' +
      '<select data-tv="pm">' + options(uniq(all.map(function (r) { return r.pm; })), "PMs") + "</select> " +
      '<select data-tv="ae">' + options(uniq(all.map(function (r) { return r.ae; })), "AEs") + "</select> " +
      '<input data-tv="q" type="search" placeholder="Customer, SO, QTE"> ' +
      '<label><input data-tv="late" type="checkbox"> Overdue only</label></div>' +
      fold("gantt", "Gantt chart") + fold("risk", "At risk") + fold("load", "Workload");
    function pick(name) { return root.querySelector('[data-tv="' + name + '"]'); }
    var view = loadView();
    pick("gantt").insertAdjacentHTML("beforebegin", controls(view));
    function readView() {
      Array.prototype.forEach.call(root.querySelectorAll("[data-tv-view]"), function (el) {
        var key = el.getAttribute("data-tv-view");
        if (key === "win" && el.value !== view.win) view.shift = 0;
        view[key] = el.value;
      });
      root.querySelector("[data-tv-custom]").hidden = view.win !== "custom";
      saveView(view);
    }
    Array.prototype.forEach.call(root.querySelectorAll("[data-tv-fold]"), function (box) {
      box.addEventListener("toggle", function () {
        try { window.localStorage.setItem("tv-fold:" + box.getAttribute("data-tv-fold"), box.open ? "open" : "closed"); } catch (e) {}
      });
    });
    function update() {
      readView();
      var pm = pick("pm").value, ae = pick("ae").value, q = pick("q").value.toLowerCase(), late = pick("late").checked;
      var rows = all.filter(function (r) {
        if (pm && r.pm !== pm) return false;
        if (ae && r.ae !== ae) return false;
        if (late && !(r.overdue || []).length) return false;
        if (q && (r.customer + " " + ident(r) + " " + r.name).toLowerCase().indexOf(q) < 0) return false;
        return true;
      });
      var late = rows.filter(function (r) { return (r.overdue || []).length; });
      var people = statuses.filter(function (s) { return !ae || s.name === ae; });
      pick("gantt").innerHTML = gantt(rows, today, data, expanded, view);
      pick("risk").innerHTML = atRisk(late);
      pick("load").innerHTML = workload(rows, people);
      pick("gantt-count").textContent = "(" + rows.length + ")";
      pick("risk-count").textContent = "(" + late.length + ")";
      pick("load-count").textContent = "(" + people.length + ")";
    }
    var expanded = {};
    root.addEventListener("click", function (ev) {
      var shift = ev.target.closest("[data-tv-shift]");
      if (shift) {
        var step = +shift.getAttribute("data-tv-shift");
        view.shift = step ? view.shift + step : 0;
        update();
        return;
      }
      if (ev.target.closest("button, a, input, select")) return;
      var row = ev.target.closest("[data-tv-expand]");
      if (!row) return;
      var id = row.getAttribute("data-tv-expand");
      expanded[id] = !expanded[id];
      update();
    });
    root.addEventListener("change", update);
    root.addEventListener("input", update);
    update();
  }

  window.TeamView = { render: render, rowsFrom: rowsFrom };
})();
