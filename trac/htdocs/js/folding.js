/* Copyright (C) 2003-2026 Edgewall Software
 * Copyright (c) 2026 update it, Inc. All rights reserved.
 *
 * This program and the accompanying materials are made available under the
 * terms of the Modified BSD License which accompanies this distribution in
 * COPYING and is available at https://trac.edgewall.org/wiki/TracLicense.
 */

(() => {

  function enableFolding(target, autofold, snap) {
    const match = /^#no(\d+)$/.exec(document.location.hash);
    const fragId = match ? Number(match[1]) : null;

    Trac.elements(target).forEach((element, index) => {
      const count = index + 1;
      // Use first child <a> as a trigger, or generate a trigger from the text
      let trigger = element.querySelector(":scope > a");
      if (!trigger) {
        trigger = document.createElement("a");
        if (snap)
          trigger.id = "no" + count;
        trigger.setAttribute("href", "#no" + count);
        trigger.append(...element.childNodes);
        element.append(trigger);
      }

      const container = trigger.parentNode.parentNode;
      trigger.addEventListener("click", event => {
        const collapsed = container.classList.toggle("collapsed");
        if (!snap || collapsed)
          event.preventDefault();
      });
      if (autofold && count !== fragId)
        container.classList.add("collapsed");
    });
  }

  // Keep the column headings and line links, but let keyboard users
  // skip the links by hiding their column from the preview header.
  function enableCollapsibleColumns(tables, recoveryAreas) {
    const areas = Trac.elements(recoveryAreas);
    const headers = Trac.elements(tables)
      .flatMap(table => Array.from(table.querySelectorAll("thead th")))
      .filter(header => !areas.includes(header));
    headers.forEach(header => {
      const table = header.closest("table");
      const area = areas.length === 1 ? areas[0] :
        areas.find(cell => cell.closest("table") === table);
      if (!area || header.querySelector("button, a"))
        return;

      const label = header.textContent;
      const hide = document.createElement("button");
      hide.type = "button";
      hide.className = "trac-code-column";
      hide.setAttribute("aria-label", _("Hide %(title)s", {title: label}));
      hide.append(...header.childNodes);
      header.append(hide);
      header.title = _("%(title)s (click to hide column)",
                       {title: header.title || label});

      const restore = document.createElement("button");
      restore.type = "button";
      restore.className = "trac-code-column recover";
      restore.textContent = _("Show %(title)s", {title: label});

      function setHidden(hidden) {
        const transfer = document.activeElement === (hidden ? hide : restore);
        header.hidden = hidden;
        // An unavailable annotator can leave a td in place of a th.
        const index = header.cellIndex;
        for (const body of table.tBodies) {
          for (const row of body.rows) {
            const cell = row.cells[index];
            if (cell)
              cell.hidden = hidden;
          }
        }
        if (hidden)
          area.prepend(restore);
        else
          restore.remove();
        if (transfer)
          (hidden ? restore : hide).focus();
      }

      header.addEventListener("click", () => setHidden(true));
      restore.addEventListener("click", () => setHidden(false));
    });
  }

  Object.assign(Trac, {enableFolding, enableCollapsibleColumns});

})();
