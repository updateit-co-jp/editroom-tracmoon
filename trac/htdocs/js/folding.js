/* Copyright (C) 2003-2026 Edgewall Software
 * Copyright (c) 2026 update it, Inc. All rights reserved.
 *
 * This program and the accompanying materials are made available under the
 * terms of the Modified BSD License which accompanies this distribution in
 * COPYING and is available at https://trac.edgewall.org/wiki/TracLicense.
 */

(function($){

  $.fn.enableFolding = function(autofold, snap) {
    var fragId = document.location.hash;
    if (fragId && /^#no\d+$/.test(fragId))
      fragId = parseInt(fragId.substr(3));
    if (snap === undefined)
      snap = false;

    var count = 1;
    return this.each(function() {
      // Use first child <a> as a trigger, or generate a trigger from the text
      var trigger = $(this).children("a").eq(0);
      if (trigger.length === 0) {
        trigger = $("<a" + (snap? " id='no" + count + "'": "")
            + " href='#no" + count + "'></a>");
        trigger.html($(this).html());
        $(this).text("");
        $(this).append(trigger);
      }

      trigger.click(function() {
        var div = $(this.parentNode.parentNode).toggleClass("collapsed");
        return snap && !div.hasClass("collapsed");
      });
      if (autofold && (count !== fragId))
        trigger.parents().eq(1).addClass("collapsed");
      count++;
    });
  };

  // Keep the column headings and line links, but let keyboard users
  // skip the links by hiding their column from the preview header.
  $.fn.enableCollapsibleColumns = function(recovery_area) {
    const areas = $(recovery_area);
    this.find("thead th").not(areas).each(function() {
      const header = this;
      const table = header.closest("table");
      const area = areas.length === 1 ? areas[0] :
        areas.filter((_, cell) => cell.closest("table") === table)[0];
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
  };

})(jQuery);
