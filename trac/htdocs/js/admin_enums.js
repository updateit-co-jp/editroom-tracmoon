/* Copyright (C) 2003-2026 Edgewall Software
 * Copyright (c) 2026 update it, Inc. All rights reserved.
 *
 * This program and the accompanying materials are made available under the
 * terms of the Modified BSD License which accompanies this distribution in
 * COPYING and is available at https://trac.edgewall.org/wiki/TracLicense.
 */

Trac.ready(() => {
  const form = document.getElementById("enumtable");
  if (!form)
    return; // all items have been removed
  const body = form.querySelector("#enumlist tbody");
  const applyButton = form.querySelector('input[name="apply"]');

  // Insert 'Revert changes' button after the 'Apply changes' button
  const revertButton = document.createElement("input");
  revertButton.type = "submit";
  revertButton.name = "revert";
  revertButton.value = _("Revert changes");
  revertButton.disabled = true;
  applyButton.after(revertButton);

  function enableButtons() {
    applyButton.disabled = false;
    revertButton.disabled = false;
  }

  // Disable the 'Apply changes' button until there is a change
  applyButton.disabled = true;
  form.querySelectorAll("input[type=radio]").forEach(radio => {
    radio.addEventListener("click", enableButtons);
  });

  form.addEventListener("submit", event => {
    // Don't prompt with a dialog if the 'Apply/Revert changes' button is pressed
    if (event.submitter === applyButton || event.submitter === revertButton)
      Trac.setWarningUnsavedChanges(false);
    if (event.submitter === revertButton) {
      // Send GET request instead of POST
      event.preventDefault();
      location = location;
    }
  });

  TracSortable.attach(body, {onSort: updateValues});

  // When user changes a select value, reorder rows
  body.addEventListener("change", event => {
    if (event.target.tagName !== "SELECT")
      return;
    const row = event.target.closest("tr");
    const others = Array.from(body.rows).filter(other => other !== row);
    const position = Number(event.target.value);
    body.insertBefore(row, others[position - 1] || null);
    updateValues(row);
  });

  // Set select values based their row and highlight those changed.
  function updateValues(moved) {
    Array.from(body.rows).forEach((row, index) => {
      const select = row.querySelector("select");
      const position = String(index + 1);
      if (row === moved || select.value !== position) {
        Trac.highlight(row, 3000);
        select.value = position;
      }
    });
    Trac.setWarningUnsavedChanges(true);
    enableButtons();
  }
});
