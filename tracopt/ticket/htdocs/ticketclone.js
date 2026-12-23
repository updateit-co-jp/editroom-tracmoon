/* Copyright (C) 2016-2026 Edgewall Software
 * Copyright (c) 2026 update it, Inc. All rights reserved.
 *
 * This program and the accompanying materials are made available under the
 * terms of the Modified BSD License which accompanies this distribution in
 * COPYING and is available at https://trac.edgewall.org/wiki/TracLicense.
 */

// Add ''Clone'' ticket action in ticket box and ticket comments.
//
// The script is added via the tracopt.ticket.clone component.
//
// It uses the following Trac global variables:
//  - from add_script_data in tracopt.ticket.clone: newticket_href, ui
//  - from add_script_data in trac.web.chrome: form_token
//  - from add_script_data in trac.ticket.web_ui:
//     * old_values: {name: value} for each field of the current ticket
//     * changes: list of objects containing the following properties,
//       {author, date, cnum, comment, comment_history, fields, permanent}
(() => {

  const SKIPPED_FIELDS = ["id", "summary", "description", "status",
                          "resolution", "reporter"];

  function captionedButton(symbol, text) {
    return ui.use_symbols ? symbol : symbol + " " + text;
  }

  function createInput(type, name, value) {
    const input = document.createElement("input");
    input.type = type;
    input.name = name;
    input.value = value ?? "";
    return input;
  }

  function addField(form, name, value) {
    form.append(createInput("hidden", "field_" + name, value));
  }

  function createCloneAction(title) {
    // the action needs to be wrapped in a <form>, as we want a POST
    const form = document.createElement("form");
    form.setAttribute("action", newticket_href);
    form.method = "post";
    const buttons = document.createElement("div");
    buttons.className = "inlinebuttons";
    const submit = createInput("submit", "clone",
                               captionedButton("+", _("Clone")));
    submit.title = title;
    buttons.append(submit, createInput("hidden", "__FORM_TOKEN", form_token),
                   createInput("hidden", "preview", ""));
    form.append(buttons);
    // from ticket's old values, prefill most of the fields for new ticket
    for (const name in old_values) {
      if (!SKIPPED_FIELDS.includes(name))
        addField(form, name, old_values[name]);
    }
    return form;
  }

  function quoteText(text) {
    if (!text)
      return "";
    const newlines = /\r\n|[\r\n\u000b\u000c\u001c\u001d\u001e\u0085\u2028\u2029]/g;
    return "> " + text.replace(newlines, (match, offset) =>
      match.length + offset !== text.length ? "\n> " : "") + "\n";
  }

  function addCloneFromComment(change) {
    const buttons = document.querySelector(
      "#trac-change-" + change.cnum + "-" + change.date +
      " .trac-ticket-buttons");
    if (!buttons)
      return;
    // clone the ticket, but use the comment as description
    const form = createCloneAction(_("Create a new ticket from this comment"));
    addField(form, "summary", _("(part of #%(ticketid)s) %(summary)s",
      {ticketid: old_values.id, summary: old_values.summary}));
    addField(form, "description", _("Copied from [%(source)s]:\n%(description)s",
      {source: "ticket:" + old_values.id + "#comment:" + change.cnum,
       description: quoteText(change.comment)}));
    insertNearReplyToComment(change.cnum, form);
  }

  Trac.ready(() => {
    if (typeof old_values === "undefined" || !old_values)
      return;
    const clone = createCloneAction(_("Create a copy of this ticket"));
    addField(clone, "summary", _("%(summary)s (cloned)",
      {summary: old_values.summary}));
    addField(clone, "description", _("Cloned from #%(id)s:\n%(description)s",
      {id: old_values.id, description: quoteText(old_values.description)}));
    insertNearReplyToDescription(clone);

    if (typeof changes !== "undefined" && changes)
      changes.filter(change => change.cnum != null && change.comment &&
                               change.permanent)
             .forEach(addCloneFromComment);
  });

})();
