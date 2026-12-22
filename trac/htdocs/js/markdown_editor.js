/* Copyright (c) 2026 update it, Inc. All rights reserved.
 *
 * This program and the accompanying materials are made available under the
 * terms of the Modified BSD License which accompanies this distribution in
 * COPYING and is available at https://trac.edgewall.org/wiki/TracLicense.
 */

// Switch the format (Trac Wiki or Markdown) of the ticket text editors.
//
// The server converts the draft (see TicketModule._send_converted_text), the
// format that is submitted is kept in the hidden "<name>_format" input.

(function() {

  function setupSwitch(sw) {
    const form = sw.closest("form");
    const name = sw.dataset.field;
    const textarea = form &&
                     form.querySelector("textarea[name='" + name + "']");
    if (!textarea)
      return;
    const hidden = sw.querySelector("input[name='" + name + "_format']");
    const baseline =
      sw.querySelector("input[name='markdown_baseline_" + name + "']");
    const error = sw.querySelector(".trac-format-error");
    const buttons = sw.querySelectorAll(".trac-format-button");
    const status = sw.querySelector(".trac-format-status");
    let controller = null;
    let pending = 0;

    var fieldNames = {field_description: "description",
                      comment: "comment", edited_comment: "edited_comment"};

    function setBaseline(value) {
      if (baseline)
        baseline.value = value;
    }

    function showFormat(format) {
      hidden.value = format;
      buttons.forEach(button => {
        button.setAttribute("aria-pressed",
                            String(button.dataset.format === format));
      });
      textarea.dataset.tracFormat = format;
      textarea.dispatchEvent(new CustomEvent("trac:format-changed"));
    }

    function showError(messages) {
      error.replaceChildren(...messages.map(message => {
        const line = document.createElement("div");
        line.textContent = message;
        return line;
      }));
      Trac.toggle(error, true);
    }

    function clearError() {
      Trac.toggle(error, false);
      error.replaceChildren();
    }

    // The draft can't be edited while the server converts it.
    function setBusy(busy) {
      buttons.forEach(button => { button.disabled = busy; });
      textarea.readOnly = busy;
      Trac.toggle(status, busy);
    }

    function cancelConversion() {
      ++pending;
      if (controller)
        controller.abort();
      controller = null;
      setBusy(false);
    }

    status.querySelector(".trac-format-cancel")
      .addEventListener("click", event => {
        event.preventDefault();
        cancelConversion();
        textarea.focus();
      });

    function convert(format) {
      if (format === hidden.value)
        return;
      const request = ++pending;
      const sent = textarea.value;
      const data = new URLSearchParams({
        __FORM_TOKEN: form.querySelector("input[name='__FORM_TOKEN']").value,
        convert_field: fieldNames[name],
        convert_format: format,
        convert_text: sent,
        convert_baseline: baseline ? baseline.value : ""
      });
      const cnum = form.querySelector("input[name='cnum_edit']");
      if (cnum)
        data.set("convert_cnum", cnum.value);
      clearError();
      setBusy(true);
      controller = new AbortController();
      // The ticket workflow contains controls named "action", which
      // shadow the corresponding HTMLFormElement property.
      fetch(form.getAttribute("action") || location.href, {
        method: "POST", body: data, credentials: "same-origin",
        headers: {"X-Requested-With": "XMLHttpRequest"},
        signal: controller.signal
      }).then(response => {
        if (!response.ok)
          throw new Error(response.status);
        return response.json();
      }).then(reply => {
        // ignore the answer of a canceled conversion
        if (request !== pending)
          return;
        controller = null;
        setBusy(false);
        // Other controls can still change a read-only textarea.
        if (textarea.value !== sent)
          return;
        if (reply.ok) {
          clearError();
          textarea.value = reply.text;
          setBaseline(reply.baseline || "");
          showFormat(reply.format);
          // let the automatic preview know
          textarea.dispatchEvent(new Event("change", {bubbles: true}));
        } else {
          showError(reply.errors);
        }
      }, () => {
        if (request !== pending)
          return;
        controller = null;
        setBusy(false);
        if (textarea.value === sent)
          showError([_("The text could not be converted.")]);
      });
    }

    buttons.forEach(button => {
      button.addEventListener("click", event => {
        event.preventDefault();
        convert(button.dataset.format);
      });
    });

    // a new edit invalidates the old reason
    textarea.addEventListener("input", clearError);
    textarea.addEventListener("trac:restore-wiki", () => {
      cancelConversion();
      clearError();
      setBaseline("");
      showFormat("wiki");
    });

    showFormat(hidden.value);
  }

  Trac.ready(() => {
    document.querySelectorAll(".trac-format-switch").forEach(setupSwitch);
  });

})();
