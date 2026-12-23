/* Copyright (C) 2016-2026 Edgewall Software
 * Copyright (c) 2026 update it, Inc. All rights reserved.
 *
 * This program and the accompanying materials are made available under the
 * terms of the Modified BSD License which accompanies this distribution in
 * COPYING and is available at https://trac.edgewall.org/wiki/TracLicense.
 */

// Add ''Delete'' buttons to ticket description and to ticket comments.
//
// The script is added via the tracopt.ticket.deleter component.
//
// It uses the following Trac global variables:
//  - from add_script_data in tracopt.ticket.deleter: ui
(() => {

  function captionedButton(symbol, text) {
    return ui.use_symbols ? symbol : symbol + " " + text;
  }

  function createDeleteAction(title, fields) {
    const form = document.createElement("form");
    form.setAttribute("action", "#");
    form.method = "get";
    const buttons = document.createElement("div");
    buttons.className = "inlinebuttons";
    for (const name in fields) {
      const input = document.createElement("input");
      input.type = "hidden";
      input.name = name;
      input.value = fields[name];
      buttons.append(input);
    }
    const submit = document.createElement("input");
    submit.type = "submit";
    submit.className = "trac-delete";
    submit.value = captionedButton("\u2013", _("Delete"));
    submit.title = title;
    buttons.append(submit);
    form.append(buttons);
    return form;
  }

  Trac.ready(() => {
    // Insert "Delete" buttons for ticket description and each comment
    insertNearReplyToDescription(
      createDeleteAction(_("Delete ticket"), {action: "delete"}), "leftmost");
    document.querySelectorAll("#changelog div.change").forEach(change => {
      // change.id looks like 'trac-change-3-1347886395121000'
      //                       0123456789012
      const [cnum, cdate] = change.id.slice(12).split("-");
      if (!cnum)
        return;
      insertNearReplyToComment(cnum, createDeleteAction(
        _("Delete comment %(num)s", {num: cnum}),
        {action: "delete-comment", cnum, cdate}), "leftmost");
    });
  });

})();
