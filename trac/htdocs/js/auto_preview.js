/* Copyright (C) 2003-2026 Edgewall Software
 * Copyright (c) 2026 update it, Inc. All rights reserved.
 *
 * This program and the accompanying materials are made available under the
 * terms of the Modified BSD License which accompanies this distribution in
 * COPYING and is available at https://trac.edgewall.org/wiki/TracLicense.
 */

// Automatic form submission and Wiki preview. The native API accepts a
// selector, a DOM element, or a collection of elements.
(function() {
  "use strict";

  function elements(target) {
    if (typeof target === "string")
      return Array.from(document.querySelectorAll(target));
    return target && target.nodeType ? [target] : Array.from(target || []);
  }

  function listen(inputs, events, trigger) {
    for (const input of inputs)
      for (const event of events.split(" "))
        input.addEventListener(event, trigger);
    // The Markdown editor and plug-ins still emit jQuery-only input/change
    // events. A browser event has already reached the native listener.
    if (window.jQuery)
      window.jQuery(inputs).on(events, function(event) {
        if (!event.originalEvent)
          trigger();
      });
  }

  function request(href, method, fields, success, failure) {
    const url = new URL(href, document.baseURI);
    const params = new URLSearchParams();
    for (const {name, value} of fields)
      params.append(name, value == null ? "" : value);
    const options = {method, credentials: "same-origin",
                     headers: {Accept: "text/html, */*; q=0.01"}};
    if (url.origin === window.origin)
      options.headers["X-Requested-With"] = "XMLHttpRequest";
    if (method === "GET" || method === "HEAD")
      url.search += (url.search ? "&" : "") + params.toString();
    else
      options.body = params;
    fetch(url, options).then(function(response) {
      if (!response.ok && response.status !== 304)
        throw new Error("Preview failed");
      return response.text();
    }).then(success, failure);
  }

  function fieldsOf(forms) {
    const fields = [];
    for (const form of forms) {
      for (const [name, value] of new FormData(form)) {
        // Never include local attachments in an automatic preview.
        if (typeof value === "string")
          fields.push({name, value: value.replace(/\r?\n/g, "\r\n")});
      }
    }
    return fields;
  }

  function changed(before, after) {
    return before.length !== after.length || before.some(function(field, i) {
      return field.name !== after[i].name || field.value !== after[i].value;
    });
  }

  function show(target, visible) {
    for (const element of elements(target)) {
      element.style.display = visible ? "" : "none";
      if (visible && getComputedStyle(element).display === "none")
        element.style.display = element.tagName === "SPAN" ? "inline" : "block";
    }
  }

  // Watch all editable controls in a form, or only the supplied controls.
  // The callback receives the ordered name/value pairs and the HTML reply.
  function autoSubmit(target, args, update, busy) {
    const selected = elements(target);
    const timeout = auto_preview_timeout * 1000;
    if (!selected.length || timeout <= 0)
      return selected;
    const watchForm = selected[0].tagName === "FORM";
    const forms = watchForm ? selected :
      Array.from(new Set(selected.map(el => el.closest("form")).filter(Boolean)));
    if (!forms.length)
      return selected;
    const controls = 'textarea, select, input:not([type]), input[type=text], ' +
                     'input[type=checkbox], input[type=radio]';
    const inputs = watchForm ?
      forms.flatMap(form => Array.from(form.querySelectorAll(controls))) : selected;
    let timer, pending = false, queued = false;
    let values = fieldsOf(forms);

    function finish(retry) {
      pending = queued = false;
      show(busy, false);
      if (retry)
        timer = setTimeout(submit, timeout);
    }

    function submit() {
      const next = fieldsOf(forms);
      if (!changed(values, next))
        return;
      pending = true;
      show(busy, true);
      const data = next.slice();
      for (const name in args)
        data.push({name, value: args[name]});
      const form = forms[0];
      // The ticket workflow contains controls named "action", which
      // shadow the corresponding HTMLFormElement property.
      const href = form.getAttribute("action") || location.href;
      const method = (form.getAttribute("method") || "GET").toUpperCase();
      request(href, method, data, function(reply) {
        const stale = queued && changed(next, fieldsOf(forms));
        finish(stale);
        if (!stale) {
          values = next;
          update(data, reply);
        }
      }, function() {
        // Preserve the last successful snapshot so a later event retries.
        finish(queued);
      });
    }

    listen(inputs, "input cut paste keydown keypress change focus blur", function() {
      if (pending)
        queued = true;
      else {
        clearTimeout(timer);
        timer = setTimeout(submit, timeout);
      }
    });
    return inputs;
  }

  function autoPreview(target, href, args, update) {
    const timeout = auto_preview_timeout * 1000;
    if (timeout <= 0)
      return;
    for (const textarea of elements(target)) {
      let timer, pending = false, last = textarea.value;
      function preview() {
        const text = textarea.value;
        if (pending || text === last)
          return;
        pending = true;
        const data = Object.assign({}, args, {__FORM_TOKEN: form_token, text});
        const fields = Object.keys(data).map(name => ({name, value: data[name]}));
        request(href, "POST", fields, function(rendered) {
          pending = false;
          // Do not overwrite the current draft with an intermediate reply.
          if (textarea.value === text) {
            last = text;
            update(textarea, text, rendered);
          } else
            trigger();
        }, function() {
          pending = false;
          if (textarea.value !== text)
            trigger();
        });
      }

      function trigger() {
        if (!pending) {
          clearTimeout(timer);
          timer = setTimeout(preview, timeout);
        }
      }
      listen([textarea], "input cut paste keydown keypress blur", trigger);
    }
  }

  function showOnPreview(target) {
    const containers = elements(target);
    return function(textarea, text, rendered) {
      // The existing server appends jQuery.loadScript/loadStyleSheet
      // instructions for Wiki processors. Keep their loader when installed.
      if (window.jQuery && /<script\b/i.test(rendered))
        window.jQuery(containers).html(rendered);
      else
        for (const container of containers)
          container.innerHTML = rendered;
      show(containers, !!text);
    };
  }

  window.TracPreview = {autoSubmit, autoPreview, showOnPreview};
  // Keep the existing plug-in entry points and chaining behavior optional.
  if (window.jQuery) {
    const $ = window.jQuery;
    $.fn.autoSubmit = function(args, update, busy) {
      return $(autoSubmit(this, args, update, busy));
    };
    $.fn.autoPreview = function(href, args, update) {
      autoPreview(this, href, args, update);
      return this;
    };
    $.fn.showOnPreview = function() {
      return showOnPreview(this);
    };
  }
})();
