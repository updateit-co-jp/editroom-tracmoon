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

(() => {

  if (typeof _ == 'undefined')
    babel.Translations.load({}).install();

  // Call the listener when the document is parsed, or now if it already is.
  function ready(listener) {
    if (document.readyState === "loading")
      document.addEventListener("DOMContentLoaded", () => listener(),
                                {once: true});
    else
      listener();
  }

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

  ready(function() {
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

  // Accept a selector, an element or a collection of elements.
  function elements(target) {
    if (typeof target === "string")
      return Array.from(document.querySelectorAll(target));
    return target && target.nodeType ? [target] : Array.from(target || []);
  }

  function isVisible(element) {
    return element.getClientRects().length > 0;
  }

  // Show or hide elements, also those hidden by a style sheet.
  function toggle(target, visible) {
    for (const element of elements(target)) {
      element.style.display = visible ? "" : "none";
      if (visible && getComputedStyle(element).display === "none")
        element.style.display = "revert";
    }
  }

  function highlight(target, duration = 1000) {
    for (const element of elements(target))
      element.animate([{backgroundColor: "var(--tm-highlight, #ffb)"}, {}],
                      {duration});
  }

  function parseHTML(html) {
    const template = document.createElement("template");
    template.innerHTML = html;
    return template.content;
  }

  // Scripts in parsed HTML are inert. Replace them, once the nodes are
  // in the document, by copies that the browser executes.
  function runScripts(root) {
    const scripts = root.matches("script") ? [root] :
                    root.querySelectorAll("script");
    for (const script of scripts) {
      const copy = document.createElement("script");
      for (const {name, value} of script.attributes)
        copy.setAttribute(name, value);
      copy.textContent = script.textContent;
      script.replaceWith(copy);
    }
  }

  function setHTML(element, html) {
    element.innerHTML = html;
    runScripts(element);
  }

  function replaceWithHTML(element, html) {
    const fragment = parseHTML(html);
    const added = Array.from(fragment.children);
    element.replaceWith(fragment);
    added.forEach(runScripts);
  }

  function addAnchors(target, title) {
    title = title || _("Link here");
    for (const element of elements(target)) {
      if (!element.id)
        continue;
      const anchor = document.createElement("a");
      anchor.className = "anchor";
      anchor.textContent = " \u00B6";
      anchor.setAttribute("href", "#" + element.id);
      anchor.title = title;
      element.append(anchor);
    }
  }

  // Select only the clicked checkbox when a modifier key is pressed.
  function exclusiveOnClick(container, selector) {
    container.addEventListener("click", event => {
      const target = event.target.closest(selector);
      if (!target || !container.contains(target) ||
          !event.metaKey && !event.altKey)
        return;
      const clicked = target.tagName === "LABEL" ? target.control : target;
      container.querySelectorAll("input[type=checkbox]").forEach(checkbox => {
        checkbox.checked = checkbox === clicked;
      });
    });
    container.addEventListener("mousedown", event => {
      if (event.metaKey || event.altKey)
        event.preventDefault(); // Prevent border on Firefox.
    });
  }

  // Disable the buttons until a checkbox is checked or a file is selected.
  function disableSubmit(target, determinant) {
    const buttons = elements(target);
    const inputs = elements(determinant);
    let isDisabled;
    if (inputs.some(input => input.type === "checkbox"))
      isDisabled = () => !inputs.some(input => input.checked);
    else if (inputs.some(input => input.type === "file"))
      isDisabled = () => !inputs[0].value;
    else
      return;
    function update() {
      const disabled = isDisabled();
      for (const button of buttons) {
        button.disabled = disabled;
        if (disabled)
          button.title = _("At least one item must be selected");
        else
          button.removeAttribute("title");
      }
    }
    inputs.forEach(input => input.addEventListener("change", update));
    update();
  }

  function setEnabled(target, enabled) {
    for (const element of elements(target)) {
      element.disabled = !enabled;
      const label = element.closest("label");
      const labels = label ? [label] : element.labels || [];
      for (const label of labels)
        label.classList.toggle("disabled", !enabled);
    }
  }

  // Cancel the form's submit action after the submit button was pressed.
  // The state is reset when navigating away from the page so that the action
  // is enabled when using the back button to return to the page.
  const blockedForms = new WeakSet();

  function enableSubmit(form) {
    blockedForms.delete(form);
    form.classList.remove("trac-submit-is-disabled");
  }

  function disableOnSubmit(target) {
    const forms = new Set();
    for (const button of elements(target)) {
      const form = button.form;
      if (!form)
        continue;
      if (!forms.has(form)) {
        forms.add(form);
        form.addEventListener("submit", event => {
          if (blockedForms.has(form)) {
            event.preventDefault();
            event.stopPropagation();
          }
        });
        window.addEventListener("pagehide", () => enableSubmit(form));
      }
      button.addEventListener("click", () => {
        if (form.classList.contains("trac-submit-is-disabled"))
          blockedForms.add(form);
        else
          form.classList.add("trac-submit-is-disabled");
      });
    }
  }

  // Show the controls that toggle the deleted entries, and hide those.
  function enableToggleDeleted() {
    document.querySelectorAll(".trac-toggledeleted").forEach(control => {
      function toggleDeleted() {
        for (const sibling of control.parentElement.children) {
          if (sibling === control)
            continue;
          for (const entry of sibling.querySelectorAll(".trac-deleted"))
            toggle(entry, getComputedStyle(entry).display === "none");
        }
      }
      toggle(control, true);
      control.addEventListener("click", event => {
        event.preventDefault();
        toggleDeleted();
      });
      toggleDeleted();
    });
  }

  function loadStyleSheet(href, type, media, dark) {
    ready(() => {
      const links = document.querySelectorAll("link[rel=stylesheet]");
      for (const link of links) {
        if (link.getAttribute("href") === href) {
          link.disabled = false;
          return;
        }
      }
      const link = document.createElement("link");
      link.rel = "stylesheet";
      link.type = type || "text/css";
      link.setAttribute("href", href);
      if (media)
        link.media = media;
      if (dark)
        link.setAttribute("data-trac-dark-stylesheet", "");
      document.head.append(link);
    });
  }

  // {script.src: [listener1, listener2, ...]}
  const readyListeners = new Map();

  // Like ready(), and call the listener again whenever new content asks
  // to load the current script.
  function documentReady(listener) {
    const script = document.currentScript;
    if (script) {
      const href = script.getAttribute("src");
      if (!readyListeners.has(href))
        readyListeners.set(href, []);
      readyListeners.get(href).push(listener);
    }
    ready(listener);
  }

  function loadScript(href, type) {
    for (const script of document.head.querySelectorAll("script")) {
      if (script.getAttribute("src") === href) {
        (readyListeners.get(href) || []).forEach(listener => listener());
        return;
      }
    }
    const script = document.createElement("script");
    script.setAttribute("src", href);
    script.async = false;
    if (type && type !== "text/javascript")
      script.type = type;
    document.head.append(script);
  }

  // Prompt a warning if leaving the page with unsaved changes
  let unsavedChangesMessage;

  function warnUnsavedChanges(event) {
    event.preventDefault();
    event.returnValue = unsavedChangesMessage;
  }

  function setWarningUnsavedChanges(enabled, message) {
    if (enabled) {
      unsavedChangesMessage = message || _("You have unsaved changes. Your " +
        "changes will be lost if you leave this page before saving your " +
        "changes.");
      window.addEventListener("beforeunload", warnUnsavedChanges);
    } else {
      window.removeEventListener("beforeunload", warnUnsavedChanges);
    }
  }

  // Used for dynamically updating the height of a textarea
  window.resizeTextArea = function(id, rows) {
    const textarea = document.getElementById(id);
    if (!textarea || textarea.rows === undefined)
      return;
    textarea.style.height = "";
    textarea.rows = rows;
  };

  window.Trac = {
    ready, documentReady, loadScript, loadStyleSheet, elements, isVisible,
    toggle, highlight, parseHTML, runScripts, setHTML, replaceWithHTML,
    addAnchors, exclusiveOnClick, disableSubmit, setEnabled, disableOnSubmit,
    enableSubmit, enableToggleDeleted, setWarningUnsavedChanges
  };

  ready(() => {
    disableSubmit(".trac-disable", ".trac-disable-determinant");
    disableOnSubmit(".trac-disable-on-submit");
  });

})();
