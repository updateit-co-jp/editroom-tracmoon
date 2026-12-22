/* Copyright (C) 2003-2026 Edgewall Software
 * Copyright (c) 2026 update it, Inc. All rights reserved.
 *
 * This program and the accompanying materials are made available under the
 * terms of the Modified BSD License which accompanies this distribution in
 * COPYING and is available at https://trac.edgewall.org/wiki/TracLicense.
 */

// Create and modify custom queries (incl. support for batch modification)

(() => {

  // Create an element with the given attributes and children
  function createElement(tagName, attributes = {}, ...children) {
    const element = document.createElement(tagName);
    for (const name in attributes)
      element.setAttribute(name, attributes[name]);
    element.append(...children);
    return element;
  }

  // Create a <label>
  function createLabel(text, htmlFor) {
    const label = createElement("label", {}, text);
    if (htmlFor) {
      label.htmlFor = htmlFor;
      label.className = "control";
    }
    return label;
  }

  // Create an <input type="text">
  function createText(name, size) {
    return createElement("input", {type: "text", name, size});
  }

  // Create an <input type="checkbox">
  function createCheckbox(name, value, id) {
    return createElement("input", {type: "checkbox", id, name, value});
  }

  // Create an <input type="radio">
  function createRadio(name, value, id) {
    return createElement("input", {type: "radio", id, name, value});
  }

  // Create a button for removing a row
  function createRemoveCell(remove) {
    const button = createElement("input", {type: "button", value: "\u2013"});
    button.addEventListener("click", () => remove(button));
    return createElement("td", {},
                         createElement("div", {"class": "inlinebuttons"},
                                       button));
  }

  // Append a list of <option> to an element
  function appendOptions(element, options) {
    for (const option of options) {
      if (option !== null && typeof option === "object")
        element.append(new Option(option.name, option.value));
      else
        element.append(new Option(option, option));
    }
  }

  // Create a <select>
  function createSelect(name, options, optional, optgroups) {
    const select = createElement("select", {name});
    if (optional)
      select.append(createElement("option"));
    appendOptions(select, options);
    for (const group of optgroups || []) {
      const optgroup = createElement("optgroup", {label: group.label});
      appendOptions(optgroup, group.options);
      select.append(optgroup);
    }
    return select;
  }

  function isChecked(input) {
    return input.checked;
  }

  // The clause number is the last part of the control's name
  function getClauseNum(select) {
    return select.name.split("_").pop();
  }

  function removeButtonsAfter(select) {
    const buttons = select.nextElementSibling;
    if (buttons && buttons.matches("div.inlinebuttons"))
      buttons.remove();
  }

  window.initializeFilters = function() {
    const filters = document.getElementById("filters");
    const getAddClause = () => document.getElementById("add_clause");

    // Remove an existing row from the filters table
    function removeRow(button, propertyName) {
      const [, clauseNum, field] = propertyName.match(/^(\d+)_(.*)$/);
      const tr = button.closest("tr");

      // Keep the filter label when removing the first row
      const label = document.getElementById("label_" + propertyName);
      if (label && label.closest("tr") === tr) {
        const next = tr.nextElementSibling;
        if (next && next.classList.contains(field)) {
          const thisTh = tr.children[1];
          const nextTh = next.children[1];
          if (nextTh.getAttribute("colspan") === "1") {
            nextTh.replaceWith(thisTh);
          } else {
            nextTh.colSpan = 1;
            nextTh.before(thisTh);
            next.children[2].replaceWith(tr.children[1]);
          }
        }
      }

      // Remove the row, filter tbody or clause tbody
      const tbody = tr.closest("tbody");
      if (tbody.rows.length > 1) {
        tr.remove();
      } else {
        const table = tbody.closest("table.trac-clause");
        const clause = table.closest("tbody");
        const onlyClause = clause.parentElement.children.length === 1;
        if (table.children.length > 2 || onlyClause) {
          tbody.remove();
          if (onlyClause && table.children.length === 1)
            getAddClause().disabled = true;
        } else {
          const previous = clause.previousElementSibling;
          const addClause = clause.querySelector("#add_clause");
          if (addClause && previous) {
            const cell = previous.querySelector("tr.actions td.and");
            cell.colSpan = 2;
            cell.after(addClause.closest("td"));
          }
          if (!previous)
            clause.nextElementSibling.querySelector(":scope > tr")
              .style.display = "none";
          clause.remove();
          return;
        }
      }

      // Re-enable non-multiline filter
      const select = document.getElementById("add_filter_" + clauseNum);
      for (const option of select.options) {
        if (option.value === field)
          option.disabled = false;
      }
    }

    // Invert or flip checkboxes in the row
    filters.addEventListener("click", event => {
      const label = event.target.closest("th label");
      if (!label)
        return;
      event.preventDefault();
      const name = label.id.slice(6);
      const checkboxes = Array.from(
        filters.querySelectorAll("input[type=checkbox]"))
        .filter(checkbox => checkbox.name === name);
      const invert = event.metaKey || event.altKey;
      const allChecked = checkboxes.every(isChecked);
      checkboxes.forEach(checkbox => {
        checkbox.checked = invert ? !checkbox.checked : !allChecked;
      });
    });

    // Select only clicked checkbox and clear others
    Trac.exclusiveOnClick(filters, "td input[type=checkbox], " +
                                   "td input[type=checkbox] + label");
    const columns = document.querySelector("fieldset#columns");
    if (columns)
      Trac.exclusiveOnClick(columns, "label");

    // Make the submit buttons for removing filters client-side triggers
    filters.querySelectorAll("input[type='submit'][name^='rm_filter_']")
      .forEach(submit => {
        const propertyName = submit.name.slice(10).replace(/_\d+$/, "");
        const button = createElement("input",
                                     {type: "button", value: submit.value});
        button.addEventListener("click",
                                () => removeRow(button, propertyName));
        submit.replaceWith(button);
      });

    // Make the drop-down menu for adding a filter a client-side trigger
    function addFilter(select) {
      if (select.selectedIndex < 1)
        return;

      const field = select.value;
      const property = properties[field];
      const table = select.closest("table.trac-clause");
      const sameField = Array.from(table.querySelectorAll("tr"))
        .find(row => row.classList.contains(field));
      let tbody = sameField && sameField.closest("tbody");
      const isFirst = !tbody;
      const propertyName = getClauseNum(select) + "_" + field;
      const tr = createElement("tr", {"class": field});

      // Add the remove button
      tr.append(createRemoveCell(button => removeRow(button, propertyName)));

      // Add the row header
      const th = createElement("th", {scope: "row"});
      if (isFirst) {
        const label = createLabel(property.label);
        label.id = "label_" + propertyName;
        th.append(label);
      } else {
        th.colSpan = property.type === "time" ? 1 : 2;
        th.append(createLabel(_("or")));
      }
      tr.append(th);

      const td = createElement("td", {"class": "filter"});
      let focusElement = null;
      if (property.type === "radio") {
        td.colSpan = 2;
        for (const option of property.options) {
          const id = propertyName + "_" + option;
          const control = createCheckbox(propertyName, option, id);
          focusElement = focusElement || control;
          td.append(createElement("span", {"class": "trac-filter-option"},
                                  control, " ",
                                  createLabel(option || _("none"), id)), " ");
        }
      } else if (property.type === "checkbox") {
        td.colSpan = 2;
        focusElement = createRadio(propertyName, "1", propertyName + "_on");
        td.append(focusElement, " ",
                  createLabel(_("yes"), propertyName + "_on"), " ",
                  createRadio(propertyName, "0", propertyName + "_off"), " ",
                  createLabel(_("no"), propertyName + "_off"));
      } else if (property.type === "time") {
        td.colSpan = 2;
        td.innerHTML =
          _("<label>between %(start)s</label> <label>and %(end)s</label>",
            {start: createText(propertyName, 14).outerHTML,
             end: createText("end:" + propertyName, 14).outerHTML});
        const inputs = Array.from(td.querySelectorAll("input"));
        focusElement = inputs.find(input => input.name === propertyName);
        if (["datetime", "date", "relative"].includes(property.format)) {
          inputs.forEach(input => {
            TracDatePicker.attach(input, property.format === "datetime");
          });
        }
      } else {
        if (isFirst) {
          // Add the mode selector
          tr.append(createElement("td", {"class": "mode"},
                                  createSelect(propertyName + "_mode",
                                               modes[property.type])));
        }

        // Add the selector or text input for the actual filter value
        if (property.type === "select") {
          focusElement = createSelect(propertyName, property.options,
                                      property.optional, property.optgroups);
        } else if (["text", "id", "textarea"].includes(property.type)) {
          focusElement = createText(propertyName, 42);
        }
        if (focusElement)
          td.append(focusElement);
      }
      tr.append(td);

      if (isFirst) {
        tbody = createElement("tbody");

        // Find the insertion point for the new row. We try to keep the filter
        // rows in the same order as the options in the 'Add filter' drop-down,
        // because that's the order they'll appear in when submitted
        const following = Array.from(select.options)
          .slice(select.selectedIndex + 1)
          .map(option => Array.from(table.tBodies).find(
            body => body.rows[0].className === option.value))
          .find(Boolean);
        (following || select.closest("tbody")).before(tbody);
      }
      tbody.append(tr);

      if (focusElement)
        focusElement.focus();

      // Disable the add filter in the drop-down list
      if (["radio", "checkbox", "id"].includes(property.type))
        select.options[select.selectedIndex].disabled = true;

      select.selectedIndex = 0;

      // Enable the Or... button if it's been disabled
      const addClause = getAddClause();
      if (addClause)
        addClause.disabled = false;
    }

    // Add a new empty clause at the end by cloning the current last clause.
    // Return the drop-down menu for adding a filter to it.
    function addClause(select) {
      const clauseNum = getClauseNum(select);
      const clause = select.closest("tbody").parentElement.closest("tbody");
      const copy = clause.cloneNode(true);
      const cell = select.closest("td");
      cell.nextElementSibling.colSpan = 4;
      cell.remove();
      copy.querySelector("tr").removeAttribute("style");
      Array.from(copy.querySelectorAll("tr tbody")).slice(0, -1)
        .forEach(tbody => tbody.remove());
      const addFilterSelect = copy.querySelector("select[name^=add_filter_]");
      addFilterSelect.id = addFilterSelect.name = "add_filter_" + clauseNum;
      for (const option of addFilterSelect.options)
        option.disabled = false;
      addFilterSelect.previousElementSibling.htmlFor = addFilterSelect.id;
      copy.querySelector("select[name^=add_clause_]").name =
        "add_clause_" + (Number(clauseNum) + 1);
      clause.after(copy);
      return addFilterSelect;
    }

    // The clauses are cloned, so listen on their common container.
    filters.addEventListener("change", event => {
      const select = event.target;
      if (select.matches("select[name^=add_filter_]")) {
        addFilter(select);
      } else if (select.id === "add_clause") {
        // Add a new clause and the selected filter to it.
        const field = select.value;
        const addFilterSelect = addClause(select);
        addFilterSelect.value = field;
        addFilter(addFilterSelect);
      }
    });
    filters.querySelectorAll("select[name^=add_filter_], #add_clause")
      .forEach(removeButtonsAfter);

    const select = getAddClause();
    if (select &&
        select.closest("tbody").parentElement.children.length === 1) {
      // That is, if there are no filters added to this clause
      select.disabled = true;
    }
  };

  window.initializeBatch = function() {
    const addField = document.getElementById("add_batchmod_field");
    const batchForm = document.getElementById("batchmod_form");

    function getBatchInputName(propertyName) {
      return 'batchmod_value_' + propertyName;
    }

    // Create the appropriate input for the property.
    function createBatchInput(propertyName, property) {
      const td = createElement("td", {"class": "batchmod_property"});
      const inputName = getBatchInputName(propertyName);
      let focusElement = null;
      switch (property.type) {
        case 'select':
          focusElement = createSelect(inputName, property.options,
                                      property.optional, property.optgroups);
          focusElement.id = inputName;
          td.append(focusElement);
          break;
        case 'radio':
          for (const option of property.options) {
            const id = inputName + "_" + option;
            const control = createRadio(inputName, option, id);
            focusElement = focusElement || control;
            td.append(control, " ", createLabel(option || "none", id), " ");
          }
          break;
        case 'checkbox':
          focusElement = createRadio(inputName, "1", inputName + "_on");
          td.append(focusElement, " ",
                    createLabel(_("yes"), inputName + "_on"), " ",
                    createRadio(inputName, "0", inputName + "_off"), " ",
                    createLabel(_("no"), inputName + "_off"));
          break;
        case 'text':
          if (batch_list_properties.includes(propertyName)) {
            focusElement = appendBatchListControls(td, propertyName,
                                                   inputName);
          } else {
            focusElement = createText(inputName, 42);
            focusElement.id = inputName;
            td.append(focusElement);
          }
          break;
        case 'time':
          focusElement = createText(inputName, 42);
          focusElement.id = inputName;
          focusElement.className = "time";
          if (property.format === "datetime" || property.format === "date")
            TracDatePicker.attach(focusElement,
                                  property.format === "datetime");
          td.append(focusElement);
          break;
      }
      return [td, focusElement];
    }

    function appendBatchListControls(td, propertyName, inputName) {
      const modeSelect = createSelect("batchmod_mode_" + propertyName,
                                      batch_list_modes);
      modeSelect.id = inputName;
      const name1 = "batchmod_primary_" + propertyName;
      const name2 = "batchmod_secondary_" + propertyName;
      const text1 = createText(name1, 42);
      text1.id = name1;
      const text2 = createText(name2, 42);
      text2.id = name2;
      const label1 = createLabel(" " + batch_list_modes[0].name + ":", name1);
      const label2 = createLabel(_(" remove:"), name2);
      td.append(modeSelect, label1, text1);

      // Only mode 2 ("Add / remove") has a second text field:
      modeSelect.addEventListener("change", () => {
        if (modeSelect.selectedIndex === 2) {
          td.append(label2, text2);
          label1.textContent = _(" add:");
        } else {
          text2.remove();
          label2.remove();
          label1.textContent =
            " " + batch_list_modes[modeSelect.selectedIndex].name +
            ":"; // FIXME: french l10n
        }
      });

      return text1;
    }

    // Add a new column with checkboxes for each ticket.
    // Selecting a ticket marks it for inclusion in the batch.
    const tables = document.querySelectorAll("table.listing");
    tables.forEach(table => {
      const cells = table.querySelectorAll(".trac-query-results tr td.id");
      if (!cells.length)
        return;
      table.querySelectorAll(".trac-query-heading tr th.id")
        .forEach(th => th.before(createElement("th", {"class": "sel"})));
      cells.forEach(cell => {
        const id = cell.textContent.trim().substring(1);
        cell.before(createElement("td", {"class": "sel"},
          createElement("input", {
            type: "checkbox", name: "selected_ticket", value: id,
            title: babel.format(_("Select ticket #%(id)s for modification"),
                                {id})
          })));
      });
      table.querySelectorAll(".trac-query-summary tr td.id")
        .forEach(td => td.before(createElement("td")));
      table.querySelectorAll("tbody tr .trac-colspan")
        .forEach(cell => { cell.colSpan += 1; });
    });

    // Add a Select All checkbox at the top of the column.
    tables.forEach(window.addSelectAllCheckboxes);

    // Prevent submit of form if required items are not selected.
    const submit = document.getElementById("batchmod_submit");
    Trac.disableSubmit(submit, "input[name='selected_ticket']");
    submit.addEventListener("click", event => {
      // Remove existing validation messages.
      document.querySelectorAll(".batchmod_required")
        .forEach(message => message.remove());
      // Check that each radio property has something selected.
      for (const option of addField.options) {
        if (!option.disabled || !option.value ||
            properties[option.value].type !== "radio")
          continue;
        const radios = Array.from(
          document.getElementsByName(getBatchInputName(option.value)));
        if (radios.length && !radios.some(isChecked)) {
          // Append the error message to the last label in the row.
          const labels = radios[0].parentElement.querySelectorAll("label");
          labels[labels.length - 1].after(
            createElement("span", {"class": "batchmod_required"}, "Required"));
          event.preventDefault();
        }
      }
    });

    // Create an array of selected items on form submit.
    batchForm.addEventListener("submit", () => {
      const selected = document.querySelectorAll(
        "input[name=selected_ticket]:checked");
      document.querySelector("input[name=selected_tickets]").value =
        Array.from(selected, input => input.value).join(",");
    });

    // Collapse the form by default
    document.getElementById("batchmod_fieldset").classList.toggle("collapsed");

    // Add the new batch modify field when the user selects one from the
    // dropdown.
    addField.addEventListener("change", () => {
      if (addField.selectedIndex < 1)
        return;

      // Trac has a properties object that has information about each property
      // that filters could be built with. We use it here to add batchmod
      // fields.
      const option = addField.options[addField.selectedIndex];
      const propertyName = option.value;
      const property = properties[propertyName];
      const [batchCell, focusElement] = createBatchInput(propertyName,
                                                         property);

      const tr = createElement("tr", {id: "batchmod_" + propertyName},
        createRemoveCell(() => {
          tr.remove();
          option.disabled = false;
        }),
        // Add the header row.
        createElement("th", {scope: "row"},
                      createLabel(property.label + ":",  // FIXME: french l10n
                                  getBatchInputName(propertyName))),
        batchCell);

      // New rows are added in the same order as listed in the dropdown.
      // This is the same behavior as the filters.
      const following = Array.from(addField.options)
        .slice(addField.selectedIndex + 1).find(other => other.disabled);
      document.getElementById(following ? "batchmod_" + following.value :
                              "add_batchmod_field_row").before(tr);

      // Disable each element from the option list when it is selected.
      option.disabled = true;
      if (focusElement)
        focusElement.focus();
      addField.selectedIndex = 0;
    });

    // Make the form visible
    Trac.toggle(batchForm, true);
  };

})();
