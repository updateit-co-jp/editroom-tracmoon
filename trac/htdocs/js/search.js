/* Copyright (C) 2003-2026 Edgewall Software
 * Copyright (c) 2026 update it, Inc. All rights reserved.
 *
 * This program and the accompanying materials are made available under the
 * terms of the Modified BSD License which accompanies this distribution in
 * COPYING and is available at https://trac.edgewall.org/wiki/TracLicense.
 */

(function() {
  "use strict";

  /* Adapted from http://www.kryogenix.org/code/browser/searchhi/ */
  function highlightText(nodes, text, className, caseSensitive, marks) {
    if (!text)
      return;
    var literal = text.replace(/[\\^$.*+?()[\]{}|]/g, "\\$&");
    var matcher = new RegExp(literal, caseSensitive ? "g" : "giu");
    const multiple = /[ \t\r\n\f]/.test(className);
    function alreadyHighlighted(parent) {
      if (!parent || !parent.classList)
        return false;
      if (!multiple)
        return parent.classList.contains(className);
      // Like jQuery.hasClass, match consecutive tokens in the given order.
      const classes = parent.getAttribute("class") || "";
      const tokens = classes.match(/[^ \t\r\n\f]+/g) || [];
      return (" " + tokens.join(" ") + " ").includes(" " + className + " ");
    }
    function highlight(node) {
      if (node.nodeType == 3) { // Node.TEXT_NODE
        var parent = node.parentNode;
        if (alreadyHighlighted(parent))
          return;
        var val = node.nodeValue;
        matcher.lastIndex = 0;
        var match = matcher.exec(val);
        if (!match)
          return;
        var fragment = document.createDocumentFragment();
        var start = 0;
        do {
          fragment.appendChild(document.createTextNode(val.slice(start, match.index)));
          var span = document.createElement("span");
          span.className = className;
          span.appendChild(document.createTextNode(match[0]));
          fragment.appendChild(span);
          if (marks) marks.push(span);
          start = matcher.lastIndex;
        } while ((match = matcher.exec(val)));
        fragment.appendChild(document.createTextNode(val.slice(start)));
        parent.replaceChild(fragment, node);
      } else if (!node.matches || !node.matches("button, select, textarea")) {
        // Iterate the original children: replacing a text node changes the live NodeList.
        Array.from(node.childNodes).forEach(highlight);
      }
    }
    Array.from(nodes).forEach(highlight);
  }

  // Preserve the extension API for plugins while Trac still loads jQuery.
  if (window.jQuery && window.jQuery.fn) {
    window.jQuery.fn.highlightText = function(text, className, caseSensitive) {
      highlightText(this, text, className, caseSensitive);
      return this;
    };
  }

  function init() {
    const filters = document.querySelector("#fullsearch .filters");
    if (filters) {
      filters.addEventListener("mousedown", event => {
        if (event.metaKey || event.altKey)
          event.preventDefault();
      });
      filters.addEventListener("click", event => {
        if (!event.metaKey && !event.altKey)
          return;
        const label = event.target.closest("label");
        const clicked = label ? label.control : event.target;
        if (!clicked || !filters.contains(clicked) ||
            !clicked.matches('input[type="checkbox"]'))
          return;
        if (label)
          event.preventDefault(); // Do not toggle the selected box again.
        filters.querySelectorAll('input[type="checkbox"]').forEach(box => {
          box.checked = box === clicked;
        });
      });
    }

    const excerpts = document.getElementById("trac-search-excerpts");
    if (excerpts) {
      excerpts.addEventListener("change", toggleExcerpts);
      if (excerpts.dataset.cookieValue) {
        // History can restore either a live document or an older HTML
        // response. Read the current preference without writing it back.
        window.addEventListener("pageshow", event => {
          const [navigation] = performance.getEntriesByType("navigation");
          if (!event.persisted &&
              (!navigation || navigation.type !== "back_forward"))
            return;
          const {cookieName, cookieValue} = excerpts.dataset;
          excerpts.checked = document.cookie.split(/;\s*/)
              .includes(cookieName + "=" + cookieValue);
          showExcerpts();
        });
      }
    }

    function showExcerpts() {
      document.querySelectorAll("#results .result-excerpt").forEach(el => {
        el.hidden = !excerpts.checked;
      });
    }

    function toggleExcerpts() {
      showExcerpts();
      var options = this.dataset;
      if (options.cookieValue) {
        var cookie = options.cookieName + "=" +
                     (this.checked ? options.cookieValue : "") +
                     "; Path=" + options.cookiePath + "; SameSite=Lax";
        if (!this.checked || Number(options.cookieLifetime) > 0) {
          cookie += "; Max-Age=" +
                    (this.checked ? options.cookieLifetime : "0");
        }
        if (options.cookieSecure === "1") cookie += "; Secure";
        document.cookie = cookie;
      } else {
        // Carry the current choice across navigation without a login cookie.
        var name = this.name;
        var checked = this.checked;
        function excerptUrl(href) {
          var url = new URL(href, document.baseURI);
          if (checked) {
            url.searchParams.set(name, "on");
          } else {
            url.searchParams.delete(name);
          }
          return url.href;
        }
        history.replaceState(history.state, "", excerptUrl(window.location.href));
        document.querySelectorAll(
          "#content.search .paging a, link[rel=next], link[rel=prev]"
        ).forEach(link => { link.href = excerptUrl(link.href); });
      }
    }

    const elems = document.querySelectorAll(".searchable");
    if (!elems.length) return;

    function getSearchTerms(url) {
      if (!url) return [];
      var params = new URL(url).searchParams;
      for (var [name, query] of params) {
        if (name == "q" || name == "p") { // q= for Google, p= for Yahoo
          if (query[0] == "!") query = query.slice(1);
          var terms = [];
          query.split(/(".*?"|'.*?'|\s+)/).forEach(part => {
            if (terms.length < 10) {
              var term = part.replace(/^\s+$/, "")
                         .replace(/^['"]/, "")
                         .replace(/['"]$/, "");
              if (term.length >= 3)
                terms.push(term);
            }
          });
          return terms;
        }
      }
      return [];
    }

    var terms = getSearchTerms(document.URL);
    if (!terms.length) terms = getSearchTerms(document.referrer);
    const marks = [];
    let previous;
    function updateHighlights() {
      const hash = window.location.hash;
      const anchor = hash[1] == "/" || hash[1] == "?" ? hash : "";
      if (anchor === previous) return;
      previous = anchor;

      // Remove only the marks we added, not plugin or page markup.
      const parents = new Set();
      for (const span of marks) {
        if (!span.parentNode) continue;
        parents.add(span.parentNode);
        span.replaceWith(...span.childNodes);
      }
      marks.length = 0;
      parents.forEach(parent => parent.normalize());

      // An explicit pseudo-anchor takes precedence over the referring
      // search. Restore its terms when navigating back to the plain URL.
      if (!anchor) {
        terms.forEach((term, idx) => {
          highlightText(elems, term.toLowerCase(), "searchword" + (idx % 5),
                        false, marks);
        });
        return;
      }

      let term = anchor.slice(2);
      const ignoreCase = term.endsWith("/i");
      if (ignoreCase) term = term.slice(0, -2);
      try {
        // Browsers encode spaces and Unicode but can leave a literal "%".
        term = decodeURIComponent(term.replace(/%(?![0-9a-f]{2})/gi, "%25"));
      } catch {
        // Keep the literal text if it isn't valid percent-encoded UTF-8.
      }
      highlightText(elems, term, "searchword0", !ignoreCase, marks);
      const match = marks[anchor[1] == "?" ? marks.length - 1 : 0];
      if (match)
        window.scrollTo(0, match.getBoundingClientRect().top + window.scrollY);
    }
    window.addEventListener("hashchange", updateHighlights);
    updateHighlights();
  }

  if (document.readyState === "loading")
    document.addEventListener("DOMContentLoaded", init, {once: true});
  else
    init();
})();
