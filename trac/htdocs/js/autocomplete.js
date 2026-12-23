/* Copyright (c) 2026 update it, Inc. All rights reserved.
 *
 * This program and the accompanying materials are made available under the
 * terms of the Modified BSD License which accompanies this distribution in
 * COPYING and is available at https://trac.edgewall.org/wiki/TracLicense.
 */

// Suggest values for a text field.
//
//  - `source`, an array of strings, or a function that is called with the
//    text and an AbortSignal and returns a promise of {label, value} items
//  - `minLength`, the text length from which suggestions are shown
//  - `itemClass`, optional function returning the class name of an item
(() => {
  const DELAY = 300;
  let counter = 0;

  function attach(input, {source, minLength = 1, itemClass}) {
    const menu = document.createElement("ul");
    menu.id = "trac-autocomplete-" + ++counter;
    menu.className = "trac-autocomplete";
    menu.setAttribute("role", "listbox");
    menu.hidden = true;
    let items = [], active = -1, term = "", timer, controller;

    input.autocomplete = "off";
    input.setAttribute("role", "combobox");
    input.setAttribute("aria-autocomplete", "list");
    input.setAttribute("aria-expanded", "false");
    input.setAttribute("aria-controls", menu.id);
    document.body.append(menu);

    function lookup(text) {
      if (typeof source === "function")
        return source(text, controller.signal);
      const lower = text.toLowerCase();
      return Promise.resolve(
        source.filter(value => value.toLowerCase().includes(lower))
              .map(value => ({label: value, value})));
    }

    function close() {
      clearTimeout(timer);
      if (controller)
        controller.abort();
      controller = null;
      menu.hidden = true;
      active = -1;
      input.setAttribute("aria-expanded", "false");
      input.removeAttribute("aria-activedescendant");
    }

    function choose(index) {
      setValue(items[index].value);
      close();
    }

    function setValue(value) {
      if (input.value === value)
        return;
      input.value = value;
      input.dispatchEvent(new Event("change", {bubbles: true}));
    }

    function activate(index) {
      active = index;
      Array.from(menu.children).forEach((option, i) => {
        option.setAttribute("aria-selected", String(i === index));
        if (i === index) {
          option.scrollIntoView({block: "nearest"});
          input.setAttribute("aria-activedescendant", option.id);
        }
      });
      if (index < 0)
        input.removeAttribute("aria-activedescendant");
    }

    function show(result) {
      items = result;
      if (!items.length) {
        close();
        return;
      }
      menu.replaceChildren(...items.map((item, index) => {
        const option = document.createElement("li");
        option.id = menu.id + "-" + index;
        option.className = itemClass ? itemClass(item) : "";
        option.setAttribute("role", "option");
        option.textContent = item.label;
        // Keep the focus in the field.
        option.addEventListener("mousedown", event => event.preventDefault());
        option.addEventListener("mousemove", () => {
          if (active !== index)
            activate(index);
        });
        option.addEventListener("click", () => choose(index));
        return option;
      }));
      const rect = input.getBoundingClientRect();
      menu.style.left = rect.left + window.scrollX + "px";
      menu.style.top = rect.bottom + window.scrollY + "px";
      menu.style.minWidth = rect.width + "px";
      menu.hidden = false;
      input.setAttribute("aria-expanded", "true");
      activate(-1);
    }

    function search() {
      close();
      term = input.value;
      if (term.length < minLength || input.disabled || input.readOnly)
        return;
      const request = controller = new AbortController();
      lookup(term).then(result => {
        if (controller === request)
          show(result);
      }, () => {
        // The field remains usable without suggestions.
        if (controller === request)
          close();
      });
    }

    input.addEventListener("input", () => {
      clearTimeout(timer);
      timer = setTimeout(search, DELAY);
    });
    input.addEventListener("blur", close);
    input.addEventListener("keydown", event => {
      if (event.isComposing)
        return;
      const step = {ArrowDown: 1, ArrowUp: -1}[event.key];
      if (step) {
        event.preventDefault();
        if (menu.hidden) {
          search();
          return;
        }
        // The typed text precedes the first item.
        const count = items.length + 1;
        activate((active + 1 + step + count) % count - 1);
        input.value = active < 0 ? term : items[active].value;
      } else if (!menu.hidden && event.key === "Escape") {
        event.preventDefault();
        input.value = term;
        close();
      } else if (!menu.hidden && event.key === "Enter" && active >= 0) {
        event.preventDefault();
        choose(active);
      } else if (event.key === "Enter" || event.key === "Tab") {
        close();
      }
    });
  }

  window.TracAutocomplete = {attach};
})();
