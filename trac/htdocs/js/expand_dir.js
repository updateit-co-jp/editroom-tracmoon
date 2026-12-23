/* Copyright (C) 2003-2026 Edgewall Software
 * Copyright (c) 2026 update it, Inc. All rights reserved.
 *
 * This program and the accompanying materials are made available under the
 * terms of the Modified BSD License which accompanies this distribution in
 * COPYING and is available at https://trac.edgewall.org/wiki/TracLicense.
 */

// Enable expanding/folding folders in TracBrowser

(function(){
  var FOLDERID_COUNTER = 0;
  var SUBFOLDER_INDENT = 20;

  // enableExpandDir adds the capability to ''folder'' rows in a table
  // to be expanded and folded.
  //
  // It also teach the rows about their ancestors. It expects:
  //  - `parent_tr`, the logical parent row (`null` if there's no ancestor)
  //  - `rows`, a list of the newly created entry rows
  //  - `qargs`, additional parameters to send to the server when expanding
  //  - `autoexpand`, an optional array corresponding to a split sub-path
  //    of entries that will be expanded automatically.

  window.enableExpandDir = function(parent_tr, rows, qargs, autoexpand) {
    // the ancestors folder ids are present in the parent_tr class attribute
    var ancestor_folderids = [];

    if (parent_tr) // rows are logical children of the parent_tr row
      ancestor_folderids = Array.from(parent_tr.classList)
                                .filter(c => /^f\d+$/.test(c));
    else { // rows are toplevel rows, this is the initial call
      var anchor = window.location.hash.substr(1);
      if (anchor) {
        try {
          // Split first: only literal slashes separate directory names.
          autoexpand = anchor.split("/").map(decodeURIComponent);
        } catch (error) {
          if (!(error instanceof URIError))
            throw error;
          // Invalid percent escapes must not disable manual expansion.
          autoexpand = null;
        }
      }
    }

    var autoexpand_expander = null;
    for (const row of rows) {
      const a = row.querySelector("a.dir");

      if (a) { // then the entry is a folder
        // create new folder id
        const folderid = "f" + FOLDERID_COUNTER++;
        row.id = folderid;
        row.classList.add(folderid);

        // add the expander icon
        const expander = document.createElement("span");
        expander.className = "expander";
        expander.textContent = "\u00A0";
        expander.title = _("Expand sub-directory in place");
        expander.addEventListener("click", () => toggleDir(expander, qargs));
        a.before(expander);
        if (autoexpand && a.textContent === autoexpand[0])
          autoexpand_expander = expander;
      }

      // tie that row to ancestor folders
      row.classList.add(...ancestor_folderids);
    }

    if ( autoexpand_expander )
      toggleDir(autoexpand_expander, qargs, autoexpand.slice(1));
  }

  // handler for click event on the expander icons
  window.toggleDir = function(expander, qargs, autoexpand) {
    const tr = expander.closest("tr");
    const folderid = tr.id;
    const siblings = Array.from(tr.parentNode.children)
                          .filter(row => row !== tr);

    if (expander.classList.contains("expanded")) { // then *fold*
      expander.classList.remove("expanded");
      const next = tr.nextElementSibling;
      if (next && next.classList.contains("error")) {
        next.remove();
      } else {
        tr.classList.add("collapsed");
        Trac.toggle(siblings.filter(row => row.classList.contains(folderid)),
                    false);
      }
      expander.title = _("Re-expand directory");
      return;
    }

    // update location, unless autoexpand in progress
    const a = expander.nextElementSibling;
    if ( !autoexpand ) {
      var pathname = window.location.pathname;
      var entry_href = a.getAttribute("href");
      // normalize (PATH_INFO possibly has squashed "/")
      pathname = pathname.replace(/\/+/g, '/').replace(/\/$/, '');
      entry_href = entry_href.replace(/\/+/g, '/');
      window.location.hash = entry_href.substr(pathname.length + 1)
        .replace(/([^?]*)(\?.*)?$/, '$1');
    }

    // update sort links in column headers
    tr.closest("table").querySelectorAll("thead tr:first-child a")
      .forEach(link => {
        const href = link.getAttribute("href").replace(/#.*$/, '');
        link.setAttribute("href", href + window.location.hash);
      });

    if (tr.classList.contains("collapsed")) { // then *expand*
      tr.classList.remove("collapsed");
      expander.classList.add("expanded");
      Trac.toggle(siblings.filter(row => row.classList.contains(folderid)),
                  true);
      // Note that the above will show all the already fetched subtrees,
      // so we have to fold again the folders which were already collapsed.
      for (const folded of siblings) {
        if (folded.classList.contains("collapsed"))
          Trac.toggle(siblings.filter(row => row !== folded &&
                                             row.classList.contains(folded.id)),
                      false);
      }
    } else {                                // then *fetch*
      const td = expander.closest("td");
      const depth = parseFloat(getComputedStyle(td).paddingLeft) +
                    SUBFOLDER_INDENT;

      expander.classList.add("expanded");
      // insert "Loading ..." row
      const loading_row = document.createElement("tr");
      const loading_cell = loading_row.insertCell();
      loading_cell.className = td.className;
      loading_cell.colSpan = tr.querySelectorAll(":scope > td").length;
      loading_cell.style.paddingLeft = depth + "px";
      const loading = document.createElement("span");
      loading.className = "loading";
      loading.textContent = _("Loading %(entry)s...", {entry: a.textContent});
      loading_cell.append(loading);
      enableExpandDir(tr, [loading_row], qargs);
      tr.after(loading_row);

      function showMessage(text) {
        const message = document.createElement("i");
        message.textContent = text;
        loading.replaceChildren(message);
        loading.classList.remove("loading");
      }

      function showLoadError() {
        if (tr.classList.contains("collapsed")) {
          // Retry when a failed request finishes after the user folded it.
          loading_row.remove();
          tr.classList.remove("collapsed");
          return;
        }
        showMessage(_("(error)"));
        loading_row.classList.add("error");
      }

      function showEntries(data) {
        const html = data.trim();
        const rows = Array.from(Trac.parseHTML(html).children)
                          .filter(row => row.tagName === "TR");
        if (rows.length) {
          const visible = Trac.isVisible(tr) &&
                          expander.classList.contains("expanded");
          for (const row of rows) {
            for (const cell of row.cells) {
              if (cell.className === td.className)
                cell.style.paddingLeft = depth + "px";
            }
          }
          if (!visible)
            Trac.toggle(rows, false);
          loading_row.replaceWith(...rows);
          enableExpandDir(tr, rows, qargs, visible ? autoexpand : null);
        } else if (html) {
          showLoadError();
        } else {
          showMessage(_("(empty)"));
        }
      }

      // XHR for getting the rows corresponding to the folder entries
      const url = new URL(a.href);
      for (const name in qargs)
        url.searchParams.append(name, qargs[name]);
      fetch(url, {
        credentials: "same-origin",
        headers: {"X-Requested-With": "XMLHttpRequest"}
      }).then(response => {
        if (!response.ok)
          throw new Error(response.status);
        return response.text();
      }).then(showEntries, showLoadError);
    }
    expander.title = _("Fold directory");
  }

})();
