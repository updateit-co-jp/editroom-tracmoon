/* Copyright (C) 2003-2026 Edgewall Software
 * Copyright (c) 2026 update it, Inc. All rights reserved.
 *
 * This program and the accompanying materials are made available under the
 * terms of the Modified BSD License which accompanies this distribution in
 * COPYING and is available at https://trac.edgewall.org/wiki/TracLicense.
 */


(function($){

  window.enableBlame = function(url, reponame, original_path) {
    var message = null;
    var message_rev = null;
    let pending = null;
    // Match Href.changeset: escape each name, not the separating slashes.
    const repo_path = (reponame || "").split("/").map(encodeURIComponent)
                                      .join("/");

    function highlight(rev, active) {
      $("table.code th." + rev).parent().toggleClass("hilite", active);
    }

    function hide() {
      if (message)
        message.hide();
      highlight(message_rev, false);
      if (pending) {
        // Invalidate callbacks before abort() can invoke the error handler.
        const request = pending;
        pending = null;
        request.abort();
      }
    }

    /* for each blame cell... */
    $("table.code th.blame").each(function() {
      // determine path from the changeset link
      var a = $(this).find("a");
      var href = a.attr("href");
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
      var rev = $(this).attr("class").split(" ")[1];
      if (!rev)
        return;

      // The server sends a link for browsers without JavaScript. With
      // annotations enabled its action is to open an inline panel instead.
      const trigger = document.createElement("button");
      trigger.type = "button";
      trigger.title = a[0].title;
      trigger.textContent = a[0].textContent;
      a[0].replaceWith(trigger);

      $(this).css("cursor", "pointer").click(function() {
        var row = this.parentNode;
        // Only the link is encoded. The repository name and the fallback
        // path come directly from the template and may contain literal '%'.
        var annotate_path = decodeURIComponent(encoded_path);
        if (reponame)
          annotate_path = annotate_path.slice(reponame.length);
        if (!annotate_path)
          annotate_path = original_path;

        function show() {
          /* Display commit message for the selected revision */

          var message_w = message.get(0).offsetWidth;

          // limit message panel width to 3/5 of the row width
          var row_w = row.offsetWidth;
          var max_w = (3.0 * row_w / 5.0);
          if (!message_w || message_w > max_w) {
            message_w = max_w;
            var borderw = (3+8)*2; // borderwidth + padding on both sides
            message.css({width: message_w - borderw + "px"});
          }

          var row_offset = $(row).offset();
          var left = row_offset.left + row.offsetWidth - message_w;
          message.css({display: "block", top: row_offset.top+"px", left: left-2+"px"});

          // A cached panel can be opened from a different line of this
          // revision. Return to that line, not the one first clicked.
          const panel = message[0];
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

        if (pending || (message && message.is(":visible"))) {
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
        const request = $.get(url + [rev.substr(1), repo_path].join("/"),
                              {annotate: annotate_path}, null, "html");
        pending = request;
        request.done(function(data) {
          // Compare requests, not revisions: A -> B -> A can overlap.
          if (pending !== request)
            return;
          pending = null;
          if (!data)
            data = $.htmlFormat("<strong>$1</strong>",
                                _("(no changeset information)"));
          var button = $("<input>")
                       .attr({type: "button", value: _("Close")})
                       .click(hide);
          message = $("<div>")
                    .addClass("message")
                    .css("position", "absolute")
                    .append(
                      $('<div class="inlinebuttons"></div>').append(button),
                      $('<div class="embedded"></div>').html(data))
                    .appendTo("body");
          show();
        }).fail(function() {
          if (pending !== request)
            return;
          pending = null;
          hide();
        });
      });
    });
  }

})(jQuery);
