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
  var reservedNames = new Set();
  var busy = false;
  var preparing = false;
  var pending = [];
  var panel = document.createElement("div");
  panel.className = "trac-draft-attachments";
  var list = document.createElement("ul");
  var names = document.createElement("div");
  names.hidden = true;
  var help = document.createElement("p");
  help.textContent =
    _("Drop files or paste images here to attach them when the ticket is created.");
  var status = document.createElement("p");
  status.className = "attachment-dnd-status";
  status.setAttribute("role", "status");
  panel.append(list, names, help, status);
  editor.after(panel);
  Trac.toggle([list, status], false);

  function message(text, error) {
    status.textContent = text;
    status.classList.toggle("error", !!error);
    Trac.toggle(status, !!text);
  }

  function uniqueName(filename) {
    // Match normalize_filename() (including ZWSP and Unicode controls).
    // Python does not strip U+FEFF, so String.trim() is not suitable here.
    var name = filename.normalize("NFC").replace(/[\x00-\x1f\x7f-\x9f]/g, " ");
    var before;
    do {
      before = name;
      if (/^(?:\\|[A-Za-z]:\\)/.test(name))
        name = name.replace(/\\/g, "/");
      name = name.split("/").pop().replace(
        /^[ \u00a0\u1680\u2000-\u200b\u2028\u2029\u202f\u205f\u3000]+|[ \u00a0\u1680\u2000-\u200b\u2028\u2029\u202f\u205f\u3000]+$/g, "");
    } while (name !== before);
    if (!name)
      return null;
    // Match Attachment.filename_candidates() and splitext(), preserving
    // leading dots. Never recycle a name: the editor may still refer to
    // a deleted image.
    var dot = extensionStart(name);
    var stem = name.slice(0, dot);
    var ext = name.slice(dot);
    var candidate = name;
    for (var i = 2; reservedNames.has(candidate) && i <= 100; i++)
      candidate = stem + "." + i + ext;
    if (reservedNames.has(candidate))
      return null;
    reservedNames.add(candidate);
    return candidate;
  }

  function extensionStart(name) {
    var dot = name.lastIndexOf(".");
    return dot > 0 && /[^.]/.test(name.slice(0, dot)) ? dot : name.length;
  }

  function imageExtension(name) {
    var ext = name.slice(extensionStart(name) + 1).toLowerCase();
    return cfg.image_extensions.includes(ext) ? ext : "";
  }

  // The server renders only escaped markers for staged attachment names.
  // Associate them with local raster files in the preview, never with URLs
  // from the description, and don't upload the files until ticket creation.
  var placeholders = new WeakMap();
  function refreshPreviewImages() {
    document.querySelectorAll("#ticket img[data-trac-draft-image]")
      .forEach(function(img) {
        if (!placeholders.has(img))
          placeholders.set(img, img.getAttribute("src"));
        var entry = files.find(file => file.name === img.dataset.tracDraftImage &&
                                      file.image);
        if (entry) {
          if (!entry.url) {
            var mime = {jpg: "jpeg", ico: "x-icon"}[entry.image] || entry.image;
            entry.url = URL.createObjectURL(new Blob([entry.file],
                                                    {type: "image/" + mime}));
          }
          img.src = entry.url;
        } else
          img.src = placeholders.get(img);
      });
  }

  function releaseImage(entry) {
    if (entry.url) {
      URL.revokeObjectURL(entry.url);
      entry.url = null;
    }
  }

  // Generated URLs last as long as the selected files, including across
  // successive preview replacements. Handle back/forward cache restoration.
  window.addEventListener("pagehide", () => files.forEach(releaseImage));
  window.addEventListener("pageshow", refreshPreviewImages);
  form.addEventListener("trac:ticket-preview-replaced", refreshPreviewImages);

  var imagePicker = null;
  var imageButton = null;
  function closeImagePicker() {
    if (!imagePicker)
      return;
    imageButton.setAttribute("aria-expanded", "false");
    imagePicker.remove();
    imagePicker = imageButton = null;
  }

  function insertImage(entry) {
    var target = "./" + encodeURIComponent(entry.name).replace(/[!'()*]/g,
      c => "%" + c.charCodeAt(0).toString(16).toUpperCase());
    var markdown = form.elements[editor.name + "_format"]?.value === "markdown";
    var markup = markdown ? "![](" + target + ")" :
                            "[[Image(" + target + ", nolink)]]";
    var scroll = editor.scrollTop;
    editor.focus();
    editor.setRangeText(markup, editor.selectionStart, editor.selectionEnd,
                        "end");
    editor.scrollTop = scroll;
    editor.dispatchEvent(new Event("input", {bubbles: true}));
  }

  editor.addEventListener("trac:pick-image", function(event) {
    var {toolbar, insertManually} = event.detail;
    var button = toolbar.querySelector(".trac-wikitoolbar-img");
    var wasOpen = imageButton === button;
    closeImagePicker();
    if (wasOpen) {
      event.preventDefault();
      return;
    }
    var images = files.filter(file => file.image);
    if (!images.length)
      return;
    event.preventDefault();
    var chooseAttachment = _("Choose an attachment");
    var select = document.createElement("select");
    select.setAttribute("aria-label", chooseAttachment);
    select.append(new Option(chooseAttachment, ""));
    images.forEach((entry, i) => select.append(new Option(entry.name, i)));
    select.append(new Option(_("Enter image source manually"), "manual"));
    var insert = document.createElement("button");
    insert.type = "button";
    insert.textContent = _("Insert image");
    insert.disabled = true;
    select.addEventListener("change", () => {
      insert.disabled = select.value === "";
    });
    insert.addEventListener("click", () => {
      var value = select.value;
      closeImagePicker();
      if (busy || editor.readOnly || editor.disabled)
        return;
      if (value === "manual")
        insertManually();
      else if (value !== "" && files.includes(images[Number(value)]))
        insertImage(images[Number(value)]);
    });
    imagePicker = document.createElement("div");
    imagePicker.className = "trac-image-picker";
    imagePicker.append(select, insert);
    imagePicker.addEventListener("keydown", event => {
      if (event.key === "Escape") {
        event.preventDefault();
        closeImagePicker();
        button.focus();
      }
    });
    toolbar.after(imagePicker);
    imageButton = button;
    button.setAttribute("aria-expanded", "true");
    select.focus();
  });
  function closePopupOutside(event) {
    if (imagePicker && !imageButton.contains(event.target) &&
        !imagePicker.contains(event.target))
      closeImagePicker();
  }
  document.addEventListener("click", closePopupOutside);
  document.addEventListener("focusin", closePopupOutside);

  function renderFiles() {
    closeImagePicker();
    list.replaceChildren(...files.map(function(file, index) {
      var label = file.image ? _("Image: %(filename)s", {filename: file.name}) :
                               _("Attachment: %(filename)s", {filename: file.name});
      var item = document.createElement("li");
      var button = document.createElement("button");
      button.type = "button";
      button.textContent = _("Remove");
      button.setAttribute("aria-label",
                          _("Remove %(filename)s", {filename: file.name}));
      button.addEventListener("click", function() {
        files.splice(index, 1);
        refreshPreviewImages();
        releaseImage(file);
        message("");
        renderFiles();
      });
      item.append(label + " ", button);
      return item;
    }));
    names.replaceChildren(...files.map(function(entry) {
      var input = document.createElement("input");
      input.type = "hidden";
      input.name = "draft_attachment_name";
      input.value = entry.name;
      return input;
    }));
    Trac.toggle(list, files.length !== 0);
    // Notify automatic preview without pretending that the text was edited.
    editor.dispatchEvent(new Event("change", {bubbles: true}));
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
        var name = uniqueName(file.name);
        if (name === null) {
          errors.push(_("Could not find a unique name for %(file)s.",
                        {file: file.name}));
          continue;
        }
        files.push({file: file, name: name, image: imageExtension(name),
                    url: null});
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
      files.forEach(function(entry) {
        data.append("editor_attachment", entry.file, entry.name);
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
          form.dispatchEvent(new Event("trac:ticket-preview-replaced"));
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
