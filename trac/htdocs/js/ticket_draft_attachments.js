/* Copyright (c) 2026 update it, Inc. All rights reserved.
 *
 * This program and the accompanying materials are made available under the
 * terms of the Modified BSD License which accompanies this distribution in
 * COPYING and is available at https://trac.edgewall.org/wiki/TracLicense.
 */

/* Drop files or paste images into the description of a new ticket.
 */
Trac.ready(function() {
  var cfg = window.ticket_draft_attachments;
  var editor = document.getElementById("field-description");
  if (!cfg || !editor || !editor.form || !window.FormData || !window.fetch)
    return;

  var form = editor.form;
  var files = [];
  var busy = false;
  var preparing = false;
  var pending = [];
  var panel = document.createElement("div");
  panel.className = "trac-draft-attachments";
  var list = document.createElement("ul");
  var help = document.createElement("p");
  help.textContent =
    _("Drop files or paste images here to attach them when the ticket is created.");
  var status = document.createElement("p");
  status.className = "attachment-dnd-status";
  status.setAttribute("role", "status");
  panel.append(list, help, status);
  editor.after(panel);
  Trac.toggle([list, status], false);

  function message(text, error) {
    status.textContent = text;
    status.classList.toggle("error", !!error);
    Trac.toggle(status, !!text);
  }

  function renderFiles() {
    list.replaceChildren(...files.map(function(file, index) {
      var ext = file.name.split(".").pop().toLowerCase();
      var image = file.name.indexOf(".") !== -1 &&
                  cfg.image_extensions.indexOf(ext) !== -1;
      var label = image ? _("Image: %(filename)s", {filename: file.name}) :
                          _("Attachment: %(filename)s", {filename: file.name});
      var item = document.createElement("li");
      var button = document.createElement("button");
      button.type = "button";
      button.textContent = _("Remove");
      button.setAttribute("aria-label",
                          _("Remove %(filename)s", {filename: file.name}));
      button.addEventListener("click", function() {
        files.splice(index, 1);
        message("");
        renderFiles();
      });
      item.append(label + " ", button);
      return item;
    }));
    Trac.toggle(list, files.length !== 0);
  }

  function hasFiles(event) {
    return event.dataTransfer &&
           Array.prototype.indexOf.call(event.dataTransfer.types, "Files") !== -1;
  }

  ['dragover', 'drop'].forEach(function(type) {
    window.addEventListener(type, function(event) {
      if (hasFiles(event))
        event.preventDefault();
    });
  });
  editor.addEventListener("dragover", function(event) {
    if (!hasFiles(event))
      return;
    event.preventDefault();
    if (!busy && !editor.readOnly) {
      event.dataTransfer.dropEffect = "copy";
      editor.classList.add("trac-editor-file-drop");
    }
  });
  editor.addEventListener("dragleave", function() {
    editor.classList.remove("trac-editor-file-drop");
  });
  editor.addEventListener("drop", function(event) {
    editor.classList.remove("trac-editor-file-drop");
    if (!hasFiles(event))
      return;
    event.preventDefault();
    if (busy || editor.readOnly)
      return;

    queueFiles(event.dataTransfer.files, false);
  });

  editor.addEventListener("paste", function(event) {
    if (editor.disabled || editor.readOnly || cfg.max_size === 0)
      return;
    var images = window.tracGetPastedAttachmentImages(event, cfg.image_extensions);
    if (!images.length)
      return;
    // While the form is being sent, the status line already explains
    // why nothing happens. Do not leave the image to the browser.
    event.preventDefault();
    if (busy)
      return;
    queueFiles(images, true);
  });

  function queueFiles(entries, pasted) {
    Array.from(entries).forEach(function(file) {
      pending.push({file: file, pasted: pasted});
    });
    prepareFiles();
  }

  async function prepareFiles() {
    if (preparing)
      return;
    preparing = true;
    var errors = [];
    var notices = [];
    try {
      while (pending.length) {
        var entry = pending.shift();
        var file = entry.file;
        if (!file.size) {
          errors.push(_("Can't upload empty file") + ": " + file.name);
          continue;
        }
        if (files.length >= cfg.max_count) {
          var limit = _("Too many files selected for this ticket (maximum %(count)s).",
                        {count: cfg.max_count});
          if (errors.indexOf(limit) === -1)
            errors.push(limit);
          continue;
        }
        var oversized = cfg.max_size >= 0 && file.size > cfg.max_size;
        if (oversized || entry.pasted) {
          if (window.tracOptimizeAttachmentImage) {
            message(_("Optimizing image…"));
            var original = file;
            try {
              file = await window.tracOptimizeAttachmentImage(
                original, {maxBytes: cfg.max_size,
                           maxSide: entry.pasted ? 1920 : undefined}) || original;
            } catch (e) {
              file = original;
            }
            if (file !== original &&
                (cfg.max_size < 0 || file.size <= cfg.max_size)) {
              notices.push(_("An optimized copy of %(file)s will be uploaded (%(before)s → %(after)s bytes).",
                             {file: file.name, before: original.size, after: file.size}));
            }
          }
          if (cfg.max_size >= 0 && file.size > cfg.max_size) {
            errors.push(_("File exceeds the maximum attachment size") +
                        ": " + file.name);
            continue;
          }
        }
        files.push(file);
      }
    } finally {
      preparing = false;
      renderFiles();
      message(errors.concat(notices).join("\n"), errors.length !== 0);
    }
  }

  // A full navigation can't restore local File objects on preview or on
  // a validation error. Keep this form and its queue until creation succeeds.
  form.addEventListener("submit", function(event) {
    if (!files.length && !preparing)
      return;
    event.preventDefault();
    event.stopImmediatePropagation();
    Trac.enableSubmit(form);
    if (preparing) {
      message(_("Optimizing image…"), false);
      return;
    }
    if (busy)
      return;

    var data = new FormData(form);
    var preview = event.submitter && event.submitter.name === "preview";
    var requestHref = form.getAttribute("action");
    if (preview) {
      data.append("preview", "1");
    } else {
      data.append("submit_editor_attachments", "1");
      files.forEach(function(file) {
        data.append("editor_attachment", file, file.name);
      });
    }

    busy = true;
    var controls = Array.from(form.querySelectorAll(
      "input:enabled, select:enabled, textarea:enabled, button:enabled"));
    controls.forEach(function(control) { control.disabled = true; });
    message(preview ? _("Loading…") : _("Creating ticket and uploading attachments…"));
    function unlock() {
      busy = false;
      controls.forEach(function(control) { control.disabled = false; });
    }

    fetch(requestHref, {
      method: "POST", body: data, credentials: "same-origin",
      headers: {"X-Requested-With": "XMLHttpRequest"}
    }).then(function(response) {
      if (preview) {
        if (!response.ok || response.redirected)
          throw new Error();
        return response.text().then(function(html) {
          var reply = Trac.parseHTML(html);
          if (!Array.from(reply.children).some(el => el.id === "ticket"))
            throw new Error();
          Trac.replaceWithHTML(document.getElementById("ticket"), html);
          message("");
          unlock();
        });
      }
      return response.json().then(function(result) {
        if (!result.ok) {
          message((result.errors || []).join("\n") || _("Upload failed"), true);
          unlock();
          return;
        }
        if (result.notices && result.notices.length)
          window.alert(result.notices.join("\n"));
        window.location.assign(result.href);
      });
    }).catch(function() {
      message(preview ? _("The preview could not be loaded.") :
              _("Could not confirm ticket creation. Check whether it was created before trying again."),
              true);
      unlock();
    });
  }, true);
});
