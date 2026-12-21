/* Copyright (C) 2003-2026 Edgewall Software
 * Copyright (c) 2026 update it, Inc. All rights reserved.
 *
 * This program and the accompanying materials are made available under the
 * terms of the Modified BSD License which accompanies this distribution in
 * COPYING and is available at https://trac.edgewall.org/wiki/TracLicense.
 */

(() => {
  function addSelectAllCheckboxes(table) {
    if (!table.querySelector("tr td.sel"))
      return;

    table.querySelectorAll("tr th.sel").forEach(heading => {
      const body = heading.closest("thead, tbody")?.nextElementSibling;
      const toggle = document.createElement("input");
      toggle.type = "checkbox";
      toggle.name = "toggle_group";
      toggle.title = _("Toggle group");
      heading.append(toggle);

      if (!body)
        return;
      function checkboxes() {
        return Array.from(body.querySelectorAll("tr td.sel input"));
      }
      toggle.addEventListener("click", () => {
        const inputs = checkboxes();
        inputs.forEach(input => { input.checked = toggle.checked; });
        inputs.forEach(input => {
          input.dispatchEvent(new Event("change", {bubbles: true}));
        });
      });
      body.querySelectorAll("tr td.sel").forEach(cell => {
        cell.addEventListener("click", () => {
          const inputs = checkboxes();
          const selected = inputs.filter(input => input.checked).length;
          toggle.checked = selected === inputs.length;
          toggle.indeterminate = selected > 0 && !toggle.checked;
        });
      });
    });
  }

  window.addSelectAllCheckboxes = addSelectAllCheckboxes;
  document.addEventListener("DOMContentLoaded", () => {
    document.querySelectorAll("table[data-trac-select-all]")
      .forEach(addSelectAllCheckboxes);
  }, {once: true});
})();

(function($){

  if (typeof _ == 'undefined')
    babel.Translations.load({}).install();

  function copyCodeWithSelection(text) {
    // Ordinary HTTP origins cannot use the Clipboard API. Run this
    // synchronously during the button activation when it is unavailable.
    const field = document.createElement("textarea");
    field.className = "trac-code-copy-buffer";
    field.readOnly = true;
    field.value = text;
    const active = document.activeElement;
    const selection = window.getSelection();
    const ranges = [];
    for (let i = 0; i < selection.rangeCount; i++)
      ranges.push(selection.getRangeAt(i).cloneRange());

    document.body.append(field);
    try {
      field.focus({preventScroll: true});
      field.select();
      field.setSelectionRange(0, field.value.length);
      return document.execCommand("copy");
    } catch (error) {
      return false;
    } finally {
      field.remove();
      if (active)
        active.focus({preventScroll: true});
      selection.removeAllRanges();
      for (const range of ranges)
        selection.addRange(range);
    }
  }

  async function copyCode(text) {
    try {
      if (navigator.clipboard &&
          typeof navigator.clipboard.writeText === "function") {
        await navigator.clipboard.writeText(text);
        return true;
      }
    } catch (error) {
      // A browser can deny access even when the Clipboard API is exposed.
    }
    return copyCodeWithSelection(text);
  }

  function getWikiCodeText(source) {
    if (source.tagName === "PRE")
      return source.textContent;
    const cells = source.querySelectorAll(":scope > tbody > tr > td:last-child");
    const lines = Array.from(cells, cell => cell.textContent);
    // Mimeview normally retains line endings in the cells. Renderers can
    // also supply a list of lines without their terminators.
    return lines.map((line, i) => i < lines.length - 1 && !line.endsWith("\n")
                                ? line + "\n" : line).join("");
  }

  $(function() {
    const selector = "pre.wiki, .wiki-code > .code > pre, " +
                     ".wiki-code > table.code";
    const enhanced = new WeakSet();

    const SVG_NS = "http://www.w3.org/2000/svg";
    const ICONS = {
      copy: ["M9 9h10v10H9z", "M5 15V5h10"],
      done: ["M5 12.5l4.5 4.5L19 7.5"],
      failed: ["M6 6l12 12", "M18 6L6 18"]
    };

    function createIcon(name) {
      const svg = document.createElementNS(SVG_NS, "svg");
      svg.setAttribute("viewBox", "0 0 24 24");
      svg.setAttribute("width", "16");
      svg.setAttribute("height", "16");
      svg.setAttribute("aria-hidden", "true");
      svg.setAttribute("focusable", "false");
      svg.setAttribute("class", "trac-code-copy-icon-" + name);
      for (const d of ICONS[name]) {
        const path = document.createElementNS(SVG_NS, "path");
        path.setAttribute("d", d);
        svg.append(path);
      }
      return svg;
    }

    function addCopyButton(source) {
      if (enhanced.has(source) || !getWikiCodeText(source))
        return;
      enhanced.add(source);

      // The button is placed inside a wrapper, since a scrollable block
      // cannot hold an overlay that stays at its top right corner.
      const block = source.matches("pre.wiki")
        ? source : source.closest(".wiki-code");
      const wrapper = document.createElement("div");
      wrapper.className = "trac-code-block";
      const button = document.createElement("button");
      button.type = "button";
      button.className = "trac-code-copy";
      const label = _("Copy to clipboard");
      button.title = label;
      button.setAttribute("aria-label", label);
      button.append(createIcon("copy"), createIcon("done"),
                    createIcon("failed"));
      const status = document.createElement("span");
      status.className = "trac-code-copy-status";
      status.setAttribute("role", "status");
      block.before(wrapper);
      wrapper.append(block, status, button);

      let copying = false;
      let timer = null;
      button.addEventListener("click", async function() {
        if (copying)
          return;
        copying = true;
        clearTimeout(timer);
        button.removeAttribute("data-state");
        status.textContent = "";
        try {
          const ok = await copyCode(getWikiCodeText(source));
          button.dataset.state = ok ? "done" : "failed";
          status.textContent = ok
            ? _("Copied to clipboard")
            : _("Copy failed. Select the code and copy it manually.");
          button.title = status.textContent;
          timer = setTimeout(function() {
            button.removeAttribute("data-state");
            button.title = label;
            if (ok)
              status.textContent = "";
          }, ok ? 2000 : 5000);
        } finally {
          copying = false;
        }
      });
    }

    document.body.querySelectorAll(selector).forEach(addCopyButton);
    // Ticket and Wiki previews replace their rendered HTML in place.
    new MutationObserver(function(records) {
      for (const record of records) {
        for (const node of record.addedNodes) {
          if (node.nodeType !== Node.ELEMENT_NODE || !node.isConnected)
            continue;
          if (node.matches(selector))
            addCopyButton(node);
          node.querySelectorAll(selector).forEach(addCopyButton);
        }
      }
    }).observe(document.body, {childList: true, subtree: true});
  });

  $.fn.addAnchor = function(title) {
    title = title || _("Link here");
    return this.filter("*[id]").each(function() {
      $("<a class='anchor'> \u00B6</a>").attr("href", "#" + this.id)
        .attr("title", title).appendTo(this);
    });
  };

  $.fn.checked = function(checked) {
    if (checked == undefined) { // getter
      if (!this.length) return false;
      return this.get(0).checked;
    } else { // setter
      return this.each(function() {
        this.checked = checked;
      });
    }
  };

  $.fn.exclusiveOnClick = function(selector) {
    var $container = $(this);
    $container.on("click", selector,
      function(event) {
        if (!event.metaKey && !event.altKey)
          return;
        var clicked;
        if (this.tagName === "LABEL") {
          if (this.htmlFor) {
            clicked = document.getElementById(this.htmlFor);
          } else {
            clicked = this.children[0];
          }
        } else {
          clicked = this;
        }
        var $clicked = $(clicked);
        $container.find(":checkbox").not(clicked).prop("checked", false);
        $clicked.prop("checked", true);
      }).mousedown(function(event) {
        if (event.metaKey || event.altKey) {
          event.preventDefault(); // Prevent border on Firefox.
        }
      });
  };

  // Conditionally disable the submit button. Returns a jQuery object.
  $.fn.disableSubmit = function(determinant) {
    determinant = $(determinant);
    var subject = $(this);
    var isDisabled;
    if (determinant.is("input:checkbox")) {
      isDisabled = function () {
          return determinant.filter(":checked").length === 0;
      }
    } else if (determinant.is("input:file")) {
      isDisabled = function () {
          return !determinant.val();
      }
    } else {
      return subject;
    }
    function toggleDisabled() {
      subject.prop("disabled", isDisabled);
      if (subject.prop("disabled")) {
        subject.attr("title", _("At least one item must be selected"))
      } else {
        subject.removeAttr("title");
      }
    }
    determinant.change(toggleDisabled);
    toggleDisabled();
    return subject;
  };

  $.fn.enable = function(enabled) {
    if (enabled == undefined) enabled = true;
    return this.each(function() {
      this.disabled = !enabled;
      var label = $(this).parents("label");
      if (!label.length && this.id) {
        label = $("label[for='" + this.id + "']");
      }
      if (!enabled) {
        label.addClass("disabled");
      } else {
        label.removeClass("disabled");
      }
    });
  };

  $.fn.getAbsolutePos = function() {
    return this.map(function() {
      var left = this.offsetLeft;
      var top = this.offsetTop;
      var parent = this.offsetParent;
      while (parent) {
        left += parent.offsetLeft;
        top += parent.offsetTop;
        parent = parent.offsetParent;
      }
      return {left: left, top: top};
    });
  };

  $.fn.scrollToTop = function() {
    return this.each(function() {
      scrollTo(0, $(this).getAbsolutePos()[0].top);
      return false;
    });
  };

  // Disable the form's submit action after the submit button is pressed by
  // replacing it with a handler that cancels the action. The handler is
  // removed when navigating away from the page so that the action will
  // be enabled when using the back button to return to the page.
  $.fn.disableOnSubmit = function() {
    this.click(function() {
      var form = $(this).closest("form");
      if (form.hasClass("trac-submit-is-disabled")) {
        form.on("submit.prevent-submit", function() {
          return false;
        });
        $(window).on("unload", function() {
          form.off("submit.prevent-submit");
        });
      } else {
        form.addClass("trac-submit-is-disabled");
        $(window).on("unload", function() {
          form.removeClass("trac-submit-is-disabled");
        })
      }
    });
  };

  $.loadStyleSheet = function(href, type, media, dark) {
    type = type || "text/css";
    $(function() {
      var link;
      $("link[rel=stylesheet]").each(function() {
        if (this.getAttribute("href") === href) {
          if (this.disabled)
            this.disabled = false;
          link = this;
          return false;
        }
      });
      if (link !== undefined)
        return;
      if (document.createStyleSheet && !media && !dark) { // MSIE
        document.createStyleSheet(href);
      } else {
        link = $("<link>", {rel: "stylesheet", type: type, href: href});
        if (media)
          link.attr("media", media);
        if (dark)
          link.attr("data-trac-dark-stylesheet", "");
        link.appendTo("head");
      }
    });
  };

  // {script.src: [listener1, listener2, ...]}
  var readyListeners = {};

  $.documentReady = function(listener) {
    var script = document.currentScript;
    if (script === undefined) {
      script = $("head script");
      script = script[script.length - 1];
    }
    if (script) {
      var href = script.getAttribute("src");
      if (!(href in readyListeners))
        readyListeners[href] = [];
      var listeners = readyListeners[href];
      listeners.push(listener);
    }
    $(listener);
  };

  $.loadScript = function(href, type) {
    var script;
    $("head script").each(function() {
      if (this.getAttribute("src") === href) {
        script = this;
        return false;
      }
    });
    if (script !== undefined) {
      // Call registered ready listeners
      $.each(readyListeners[href] || [], function(idx, listener) {
        listener.call(document, $);
      });
    } else {
      // Don't use $("<script>").appendTo("head") to avoid adding
      // "_=<timestamp>" parameter to url.
      script = document.createElement("script");
      script.src = href;
      script.async = false;
      if (type && type != "text/javascript")
        script.type = type;
      $("head")[0].appendChild(script);
    }
  };

  var warn_unsaved_changes;

  // Prompt a warning if leaving the page with unsaved changes
  $.setWarningUnsavedChanges = function(enabled, message) {
    if (enabled) {
      if (!warn_unsaved_changes) {
        $(window).on("beforeunload", function() {
          return warn_unsaved_changes;
        });
      }
      warn_unsaved_changes = message || _("You have unsaved changes. Your " +
        "changes will be lost if you leave this page before saving your " +
        "changes.");
    } else {
      $(window).off("beforeunload");
      warn_unsaved_changes = null;
    }
  };

  // Escape special HTML characters (&<>")
  var quote = {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"};

  $.htmlEscape = function(value) {
    if (typeof value != "string")
      return value;
    return value.replace(/[&<>"]/g, function(c) { return quote[c]; });
  };

  function format(str, args, escape) {
    var kwargs = args[args.length - 1];
    return str.replace(/\${?(\w+)}?/g, function(_, k) {
      var result;
      if (k.length == 1 && k >= '0' && k <= '9')
        result = args[k - '0'];
      else
        result = kwargs[k];
      return escape ? escape(result) : result;
    });
  }

  // Expand positional ($1 .. $9) and keyword ($name) arguments in a string.
  // The htmlFormat() version HTML-escapes arguments prior to substitution.
  $.format = function(str) {
    return format(str, arguments);
  };

  $.htmlFormat = function(str) {
    return format(str, arguments, $.htmlEscape);
  };

  $.template = $.format;    // For backward compatibility

  // Used for dynamically updating the height of a textarea
  window.resizeTextArea = function (id, rows) {
    var textarea = $("#" + id).get(0);
    if (!textarea || textarea.rows == undefined) return;
    $(textarea).height("");
    textarea.rows = rows;
  }

})(jQuery);
