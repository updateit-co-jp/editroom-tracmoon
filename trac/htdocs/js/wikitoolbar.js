/* Copyright (C) 2003-2026 Edgewall Software
 * Copyright (c) 2026 update it, Inc. All rights reserved.
 *
 * This program and the accompanying materials are made available under the
 * terms of the Modified BSD License which accompanies this distribution in
 * COPYING and is available at https://trac.edgewall.org/wiki/TracLicense.
 */

(function(){

  // Lucide v0.468.0, under ISC and Feather MIT (see the notices in htdocs).
  // The shapes below are the original SVG geometry; only the display size
  // and decorative semantics differ. Keep the icons local and dependency-free.
  var icons = {
    strong: [
      ["path", {"d": "M6 12h9a4 4 0 0 1 0 8H7a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1h7a4 4 0 0 1 0 8"}]
    ],
    em: [
      ["line", {"x1": "19", "x2": "10", "y1": "4", "y2": "4"}],
      ["line", {"x1": "14", "x2": "5", "y1": "20", "y2": "20"}],
      ["line", {"x1": "15", "x2": "9", "y1": "4", "y2": "20"}]
    ],
    heading: [
      ["path", {"d": "M6 12h12"}],
      ["path", {"d": "M6 20V4"}],
      ["path", {"d": "M18 20V4"}]
    ],
    link: [
      ["path", {"d": "M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"}],
      ["path", {"d": "M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"}]
    ],
    code: [
      ["path", {"d": "m18 16 4-4-4-4"}],
      ["path", {"d": "m6 8-4 4 4 4"}],
      ["path", {"d": "m14.5 4-5 16"}]
    ],
    hr: [
      ["path", {"d": "M5 12h14"}]
    ],
    np: [
      ["path", {"d": "M13 4v16"}],
      ["path", {"d": "M17 4v16"}],
      ["path", {"d": "M19 4H9.5a4.5 4.5 0 0 0 0 9H13"}]
    ],
    br: [
      ["polyline", {"points": "9 10 4 15 9 20"}],
      ["path", {"d": "M20 4v7a4 4 0 0 1-4 4H4"}]
    ],
    img: [
      ["rect", {"width": "18", "height": "18", "x": "3", "y": "3", "rx": "2", "ry": "2"}],
      ["circle", {"cx": "9", "cy": "9", "r": "2"}],
      ["path", {"d": "m21 15-3.086-3.086a2 2 0 0 0-2.828 0L6 21"}]
    ]
  };

  function toolbarIcon(type) {
    var ns = "http://www.w3.org/2000/svg";
    var svg = document.createElementNS(ns, "svg");
    var attrs = {viewBox: "0 0 24 24", width: "20", height: "20",
                 fill: "none", stroke: "currentColor", "stroke-width": "2",
                 "stroke-linecap": "round", "stroke-linejoin": "round",
                 "aria-hidden": "true"};
    Object.keys(attrs).forEach(function(key) {
      svg.setAttribute(key, attrs[key]);
    });
    icons[type].forEach(function(item) {
      var shape = document.createElementNS(ns, item[0]);
      Object.keys(item[1]).forEach(function(key) {
        shape.setAttribute(key, item[1][key]);
      });
      svg.appendChild(shape);
    });
    return svg;
  }

  window.addWikiFormattingToolbar = function(textarea) {
    if ((document.selection == undefined)
     && (textarea.setSelectionRange == undefined)) {
      return;
    }

    var toolbar = document.createElement("div");
    toolbar.className = "wikitoolbar";
    toolbar.setAttribute("role", "toolbar");
    toolbar.setAttribute("aria-label", _("Formatting"));
    if (textarea.id)
      toolbar.setAttribute("aria-controls", textarea.id);

    // Keep a single Tab stop immediately before each editor. Remember the
    // last focused tool so Shift+Tab returns to it after formatting text.
    var buttons = [];
    function navigate(event) {
      if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey ||
          event.isComposing)
        return;
      var index = buttons.indexOf(this);
      if (event.key === "Home")
        index = 0;
      else if (event.key === "End")
        index = buttons.length - 1;
      else if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
        var rtl = getComputedStyle(toolbar).direction === "rtl";
        var step = (event.key === "ArrowRight") !== rtl ? 1 : -1;
        index = (index + step + buttons.length) % buttons.length;
      } else
        return;
      event.preventDefault();
      buttons[index].focus();
    }

    function addButton(type, title, fn, markdownTitle, markdownFn) {
      var button = document.createElement("button");
      button.type = "button";
      button.className = "trac-wikitoolbar-" + type + " trac-wikitoolbar-button";
      button.appendChild(toolbarIcon(type));
      var markdown = false;
      function updateFormat() {
        markdown = !!markdownFn && textarea.dataset.tracFormat === "markdown";
        button.title = markdown && markdownTitle ? markdownTitle : title;
        button.setAttribute("aria-label", button.title);
      }
      if (markdownFn)
        textarea.addEventListener("trac:format-changed", updateFormat);
      updateFormat();
      button.onclick = function() {
        if (!textarea.disabled && !textarea.readOnly) {
          if (markdown) {
            markdownFn();
          } else {
            try { fn() } catch (e) { }
          }
        }
      };
      button.tabIndex = buttons.length ? -1 : 0;
      buttons.push(button);
      button.addEventListener("keydown", navigate);
      button.addEventListener("focus", function() {
        for (var tool of buttons)
          tool.tabIndex = tool === button ? 0 : -1;
      });
      toolbar.appendChild(button);
    }

    function encloseSelection(prefix, suffix) {
      textarea.focus();
      var start, end, sel, scrollPos, subst;
      if (document.selection != undefined) {
        sel = document.selection.createRange().text;
      } else if (textarea.setSelectionRange != undefined) {
        start = textarea.selectionStart;
        end = textarea.selectionEnd;
        scrollPos = textarea.scrollTop;
        sel = textarea.value.substring(start, end);
      }
      if (sel.match(/ $/)) { // exclude ending space char, if any
        sel = sel.substring(0, sel.length - 1);
        suffix = suffix + " ";
      }
      subst = prefix + sel + suffix;
      if (document.selection != undefined) {
        var range = document.selection.createRange().text = subst;
        textarea.caretPos -= suffix.length;
      } else if (textarea.setSelectionRange != undefined) {
        textarea.value = textarea.value.substring(0, start) + subst +
                         textarea.value.substring(end);
        if (sel) {
          textarea.setSelectionRange(start + subst.length, start + subst.length);
        } else {
          textarea.setSelectionRange(start + prefix.length, start + prefix.length);
        }
        textarea.scrollTop = scrollPos;
      }
      // Setting value does not fire input. The preview timer started on
      // blur may have expired while the user was choosing a tool.
      textarea.dispatchEvent(new Event("input", {bubbles: true}));
    }

    function insertMarkdown(prefix, suffix, type) {
      textarea.focus();
      var start = textarea.selectionStart;
      var end = textarea.selectionEnd;
      var selection = textarea.value.substring(start, end);
      var scrollTop = textarea.scrollTop;
      var trailing = "";
      var cursor;
      var selectionLength = 0;
      if (type === "emphasis") {
        // Keep surrounding whitespace outside the emphasis delimiters.
        var leading = selection.match(/^\s*/)[0];
        selection = selection.substring(leading.length);
        trailing = selection.match(/\s*$/)[0];
        selection = selection.substring(0, selection.length - trailing.length);
        prefix = leading + prefix;
        if (!selection) {
          // Bare asterisk delimiters on an empty line form a horizontal rule.
          selection = _("Example");
          cursor = prefix.length;
          selectionLength = selection.length;
        }
      } else if (type === "link") {
        // The Markdown converter requires a plain-text link label.
        selection = selection.replace(/\s*\n\s*/g, " ")
                             .replace(/[\\`*_\[\]<>&|~]/g, "\\$&");
        if (selection)
          cursor = prefix.length + selection.length + suffix.length - 1;
      } else if (type === "code") {
        var runs = selection.match(/`+/g) || [];
        var fence = runs.reduce(function(fence, run) {
          return run.length < fence.length ? fence : run + "`";
        }, "```");
        prefix = "\n\n" + fence + "\n";
        suffix = (selection.endsWith("\n") ? "" : "\n") + fence + "\n\n";
      }
      var before = textarea.value.substring(0, start);
      if ((type === "block" || type === "code") && !before.trim() &&
          (!before || before.endsWith("\n"))) {
        prefix = prefix.replace(/^\n+/, "");
      }
      var text = prefix + selection + suffix + trailing;
      if (cursor === undefined)
        cursor = selection ? text.length : prefix.length;
      textarea.setRangeText(text, start, end);
      textarea.setSelectionRange(start + cursor,
                                 start + cursor + selectionLength);
      textarea.scrollTop = scrollTop;
      textarea.dispatchEvent(new Event("input", {bubbles: true}));
    }

    addButton("strong", _("Bold text: **Example**"), function() {
      encloseSelection("**", "**");
    }, null, function() {
      insertMarkdown("**", "**", "emphasis");
    });
    addButton("em", _("Italic text: ''Example''"), function() {
      encloseSelection("''", "''");
    }, _("Italic text: *Example*"), function() {
      insertMarkdown("*", "*", "emphasis");
    });
    addButton("heading", _("Heading: == Example"), function() {
      encloseSelection("\n== ", "", "Heading");
    }, _("Heading: ## Example"), function() {
      insertMarkdown("\n\n## ", "\n\n", "block");
    });
    addButton("link", _("Link: [http://www.example.com/ Example]"), function() {
      encloseSelection("[", "]");
    }, _("Link: [Example](https://example.com/)"), function() {
      insertMarkdown("[", "]()", "link");
    });
    addButton("code", _("Code block: {{{ example }}}"), function() {
      encloseSelection("\n{{{\n", "\n}}}\n");
    }, _("Code block: ```"), function() {
      insertMarkdown("", "", "code");
    });
    addButton("hr", _("Horizontal rule: ----"), function() {
      encloseSelection("\n----\n", "");
    }, _("Horizontal rule: ---"), function() {
      insertMarkdown("\n\n---\n\n", "", "block");
    });
    addButton("np", _("New paragraph"), function() {
      encloseSelection("\n\n", "");
    }, null, function() {
      insertMarkdown("\n\n", "");
    });
    addButton("br", _("Line break: \\\\"), function() {
      encloseSelection("\\\\\n", "");
    }, _("Line break: \\"), function() {
      insertMarkdown("\\\n", "");
    });
    addButton("img", _("Image: [[Image()]]"), function() {
      insertImage(function() { encloseSelection("[[Image(", ")]]"); });
    }, _("Image: ![Example](https://example.com/image.png)"), function() {
      insertImage(function() { insertMarkdown("![", "]()", "link"); });
    });

    function insertImage(insertManually) {
      // The ticket view cancels the event if it lets the user pick an image.
      const event = new CustomEvent("trac:pick-image", {
        cancelable: true, detail: {toolbar, insertManually}
      });
      if (textarea.dispatchEvent(event))
        insertManually();
    }

    // Lay the toolbar out together with the format switch of the editor.
    const form = textarea.closest("form");
    const formatSwitch = textarea.name && form &&
      Array.from(form.querySelectorAll(".trac-format-switch"))
           .find(element => element.dataset.field === textarea.name);
    if (formatSwitch)
      formatSwitch.append(toolbar);
    else
      textarea.before(toolbar);
  }

  // Add toolbar to all <textarea> elements on the page with the class 'wikitext'.
  Trac.ready(function() {
    document.querySelectorAll("textarea.wikitext")
      .forEach(textarea => addWikiFormattingToolbar(textarea));
  });

})();
