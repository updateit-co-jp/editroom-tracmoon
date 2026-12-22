(() => {

  function textOf(element) {
    return element ? element.textContent : '';
  }

  function convertDiff(name, table, pre) {
    var inline = table.classList.contains('inline');
    var ths = table.tHead.rows[0].cells;
    var afile, bfile;
    if ( inline ) {
        afile = ths[0].title;
        bfile = ths[1].title;
    } else {
        afile = textOf(ths[0].querySelector('a'));
        bfile = textOf(ths[1].querySelector('a'));
    }
    if ( afile.match(/^Revision /) ) {
        afile = 'a/' + name;
        bfile = 'b/' + name;
    }
    var lines = [
      "Index: " + name,
      "===================================================================",
      "--- " + afile.replace(/File /, ''),
      "+++ " + bfile.replace(/File /, ''),
    ];
    var sepIndex = 0;
    var oldOffset = 0, oldLength = 0, newOffset = 0, newLength = 0;
    var title = "";
    if (inline)
      title = textOf(ths[2].querySelector('em'));

    for (var i = 0; i < table.tBodies.length; i++) {
      var tBody = table.tBodies[i];
      if (i == 0 || tBody.className == "skipped") {
        if (i > 0) {
          if (!oldOffset && oldLength) oldOffset = 1
          if (!newOffset && newLength) newOffset = 1
          lines[sepIndex] = lines[sepIndex]
            .replace("{1}", oldOffset).replace("{2}", oldLength)
            .replace("{3}", newOffset).replace("{4}", newLength)
            .replace("{5}", title);
        }
        sepIndex = lines.length;
        lines.push("@@ -{1},{2} +{3},{4} @@{5}");
        oldOffset = 0, oldLength = 0, newOffset = 0, newLength = 0;
        if (tBody.className == "skipped") {
          if (inline)
            title = textOf(tBody.rows[0].cells[2].querySelector('em'));
          continue;
        }
      }
      var tmpLines = [];
      for (var j = 0; j < tBody.rows.length; j++) {
        var cells = tBody.rows[j].cells;
        var oldLineNo = parseInt(cells[0].textContent);
        var newLineNo = parseInt(cells[inline ? 1 : 2].textContent);
        if (tBody.className == 'unmod') {
          lines.push(" " + cells[inline ? 2 : 1].textContent);
          oldLength += 1;
          newLength += 1;
          if (!oldOffset) oldOffset = oldLineNo;
          if (!newOffset) newOffset = newLineNo;
        } else {
          var oldLine;
          var newLine;
          var oldTag = "-";
          var newTag = "+";
          if (inline) {
            oldLine = newLine = cells[2].textContent;
            if (cells[2].querySelector('em')) oldTag = newTag = "\\";
          } else {
            oldLine = cells[1].textContent;
            if (cells[1].querySelector('em')) oldTag = "\\";
            newLine = cells[3].textContent;
            if (cells[3].querySelector('em')) newTag = "\\";
          }
          if (!isNaN(oldLineNo)) {
            lines.push(oldTag + oldLine);
            oldLength += 1;
          }
          if (!isNaN(newLineNo)) {
            tmpLines.push(newTag + newLine);
            newLength += 1;
          }
        }
      }
      if (tmpLines.length > 0) {
        lines = lines.concat(tmpLines);
      }
    }

    if (!oldOffset && oldLength) oldOffset = 1;
    if (!newOffset && newLength) newOffset = 1;
    lines[sepIndex] = lines[sepIndex]
      .replace("{1}", oldOffset).replace("{2}", oldLength)
      .replace("{3}", newOffset).replace("{4}", newLength)
      .replace("{5}", title);

    /* remove trailing &nbsp; and join lines */
    for (var i = 0; i < lines.length; i++)
        if (lines[i]) {
            var line = lines[i].replace(/\xa0$/, '') + "\n";
            var span = document.createElement('span');
            switch (lines[i][0]) {
              case '+': span.className = 'add'; break;
              case '-': span.className = 'rem'; break;
            }
            span.textContent = line;
            pre.append(span);
        }
  }

  function addSwitcher(heading) {
    const table = Array.from(heading.parentElement.children)
      .find(sibling => sibling.tagName === "TABLE");
    if (heading.querySelector(":scope > .switch"))
      return; // already there before a preview was updated
    const name = heading.textContent.trim();
    const switcher = document.createElement("span");
    switcher.className = "switch";
    heading.prepend(switcher);
    if (!table)
      return;
    const pre = document.createElement("pre");
    pre.className = "diff";
    pre.style.display = "none";
    table.after(pre);

    function addView(label, unified) {
      const button = document.createElement("span");
      button.textContent = label;
      button.addEventListener("click", () => {
        if (unified && !pre.firstChild)
          convertDiff(name, table, pre);
        Trac.toggle(table, !unified);
        Trac.toggle(pre, unified);
        for (const other of switcher.children)
          other.classList.toggle("active", other === button);
      });
      switcher.append(button);
      return button;
    }
    addView(_("Tabular"), false).className = "active";
    addView(_("Unified"), true);
  }

  Trac.documentReady(() => {
    document.querySelectorAll("div.diff h2").forEach(addSwitcher);
  });

})();
