/* Copyright (C) 2003-2026 Edgewall Software
 * Copyright (c) 2026 update it, Inc. All rights reserved.
 *
 * This program and the accompanying materials are made available under the
 * terms of the Modified BSD License which accompanies this distribution in
 * COPYING and is available at https://trac.edgewall.org/wiki/TracLicense.
 */


(function(){

  window.enableBlame = function(url, reponame, original_path) {
    var message = null;
    var message_rev = null;
    let pending = null;
    // Match Href.changeset: escape each name, not the separating slashes.
    const repo_path = (reponame || "").split("/").map(encodeURIComponent)
                                      .join("/");

    function highlight(rev, active) {
      if (!rev)
        return;
      document.querySelectorAll("table.code th." + CSS.escape(rev))
        .forEach(cell => cell.parentElement.classList.toggle("hilite", active));
    }

    function hide() {
      if (message)
        message.style.display = "none";
      highlight(message_rev, false);
      if (pending) {
        // Invalidate callbacks before abort() can reject the response.
        const request = pending;
        pending = null;
        request.abort();
      }
    }

    /* for each blame cell... */
    document.querySelectorAll("table.code th.blame").forEach(cell => {
      // determine path from the changeset link
      const a = cell.querySelector("a");
      let href = a && a.getAttribute("href");
      if (!href)
        return; // was "Rev" column title

      var encoded_path = "";
      if (href) {
        href = href.slice(href.indexOf("changeset/") + 10);
        var sep = href.indexOf("/");
        if (sep > 0)
          encoded_path = href.slice(sep + 1);
      }

      // determine rev from th class, which is of the form "blame r123"
      var rev = cell.className.split(" ")[1];
      if (!rev)
        return;

      // The server sends a link for browsers without JavaScript. With
      // annotations enabled its action is to open an inline panel instead.
      const trigger = document.createElement("button");
      trigger.type = "button";
      trigger.title = a.title;
      trigger.textContent = a.textContent;
      a.replaceWith(trigger);

      cell.style.cursor = "pointer";
      cell.addEventListener("click", () => {
        const row = cell.parentNode;
        // Only the link is encoded. The repository name and the fallback
        // path come directly from the template and may contain literal '%'.
        var annotate_path = decodeURIComponent(encoded_path);
        if (reponame)
          annotate_path = annotate_path.slice(reponame.length);
        if (!annotate_path)
          annotate_path = original_path;

        function show() {
          /* Display commit message for the selected revision */

          var message_w = message.offsetWidth;

          // limit message panel width to 3/5 of the row width
          var row_w = row.offsetWidth;
          var max_w = (3.0 * row_w / 5.0);
          if (!message_w || message_w > max_w) {
            message_w = max_w;
            var borderw = (3+8)*2; // borderwidth + padding on both sides
            message.style.width = message_w - borderw + "px";
          }

          const row_rect = row.getBoundingClientRect();
          const left = row_rect.left + window.scrollX + row.offsetWidth -
                       message_w;
          message.style.display = "block";
          message.style.top = row_rect.top + window.scrollY + "px";
          message.style.left = left - 2 + "px";

          // A cached panel can be opened from a different line of this
          // revision. Return to that line, not the one first clicked.
          const panel = message;
          const close = panel.querySelector(".inlinebuttons input");
          close.onclick = () => trigger.focus();
          panel.onkeydown = event => {
            if (event.key === "Escape") {
              event.preventDefault();
              close.click();
            }
          };
          // A late response must not steal focus after Tab moved elsewhere.
          if (trigger.matches(":focus-visible"))
            close.focus();
        }

        if (pending || (message && Trac.isVisible(message))) {
          hide();
          if (message_rev === rev)
            return;
        }

        highlight(rev, true);
        if (message && message_rev === rev) {
          show();
          return;
        }

        if (message) {
          message.remove();
          message = null;
        }
        message_rev = rev;
        const request = new AbortController();
        pending = request;
        const params = new URLSearchParams({annotate: annotate_path});
        fetch(url + [rev.slice(1), repo_path].join("/") + "?" + params, {
          credentials: "same-origin",
          headers: {"X-Requested-With": "XMLHttpRequest"},
          signal: request.signal
        }).then(response => {
          if (!response.ok)
            throw new Error(response.status);
          return response.text();
        }).then(data => {
          // Compare requests, not revisions: A -> B -> A can overlap.
          if (pending !== request)
            return;
          pending = null;
          const button = document.createElement("input");
          button.type = "button";
          button.value = _("Close");
          button.addEventListener("click", hide);
          const buttons = document.createElement("div");
          buttons.className = "inlinebuttons";
          buttons.append(button);
          const embedded = document.createElement("div");
          embedded.className = "embedded";
          message = document.createElement("div");
          message.className = "message";
          message.style.position = "absolute";
          message.append(buttons, embedded);
          document.body.append(message);
          if (data) {
            Trac.setHTML(embedded, data);
          } else {
            const empty = document.createElement("strong");
            empty.textContent = _("(no changeset information)");
            embedded.append(empty);
          }
          show();
        }, () => {
          if (pending !== request)
            return;
          pending = null;
          hide();
        });
      });
    });
  }

})();
