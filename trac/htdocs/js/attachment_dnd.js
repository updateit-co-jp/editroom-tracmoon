/* Copyright (c) 2026 update it, Inc. All rights reserved.
 *
 * This program and the accompanying materials are made available under the
 * terms of the Modified BSD License which accompanies this distribution in
 * COPYING and is available at https://trac.edgewall.org/wiki/TracLicense.
 */

/* Drag-and-drop attachment upload for the ticket view.
 *
 * Files dropped anywhere onto the page content are uploaded one by one
 * through the regular attachment form endpoint (action=new) using
 * XMLHttpRequest. The server applies the same validation, permission
 * and size checks as for the "Attach file" form; the client-side size
 * check only avoids pointless uploads.
 *
 * Expects the global `attachment_dnd` set by the server:
 *   { href: upload URL, refresh_href: attachment-list URL, max_size: bytes or -1,
 *     token: form token }
 */
Trac.ready(function() {
  var cfg = window.attachment_dnd;
  var target = document.getElementById('attachments');
  if (!cfg || !target || !window.FormData)
    return;
  // Files can be dropped anywhere in the page content; the attachment
  // section only shows the status, the hint and the refreshed list.
  var zone = document.getElementById('content') || document.body;

  var comment = document.getElementById('comment');
  var pendingInsertions = 0;
  var pasteAnchors = new Set();
  var pasteValue = "";
  var inserting = false;
  var inputStart;
  var backwardDelete;
  var composition;
  var compositionWaiters = new Set();
  var queue = [];
  var uploading = false;
  var succeeded = 0;
  var failures = [];
  var optimized = [];
  // State of the files that came from the inline panel in this batch
  var panelUsed = false;
  var panelFailed = false;
  var panelDone = [];
  var dragDepth = 0;
  var noticeTimer;
  var refreshRequest;
  var statusBox = createMessage('attachment-dnd-status');
  target.prepend(statusBox);
  var refreshWarning = createMessage('attachment-dnd-status error');
  statusBox.after(refreshWarning);
  var dropHint = createMessage('attachment-dnd-hint');
  dropHint.removeAttribute('role');
  dropHint.textContent = _("Drop files here to attach them");
  target.append(dropHint);

  function createMessage(className) {
    var element = document.createElement('p');
    element.className = className;
    element.setAttribute('role', 'status');
    Trac.toggle(element, false);
    return element;
  }

  function hasFiles(event) {
    var types = event.dataTransfer && event.dataTransfer.types;
    return !!types && Array.prototype.indexOf.call(types, 'Files') !== -1;
  }

  function setActive(active) {
    zone.classList.toggle('attachment-dnd-active', active);
    Trac.toggle(dropHint, active);
  }

  function showNotice(text, isError) {
    statusBox.classList.toggle('error', isError);
    statusBox.textContent = text;
    Trac.toggle(statusBox, true);
  }

  // `fields` are additional form fields (description, author, replace)
  // sent with every file of this batch.
  function enqueue(files, fields, fromPanel, editor, pasteOffset) {
    clearTimeout(noticeTimer);
    if (fromPanel)
      panelUsed = true;
    Array.from(files).forEach(function(file) {
      if (file.size === 0) {
        failures.push(_("Can't upload empty file") + ': ' + file.name);
        if (fromPanel)
          panelFailed = true;
        return;
      }
      if (editor)
        pendingInsertions++;
      var anchor;
      if (pasteOffset !== undefined) {
        anchor = {offset: pasteOffset};
        pasteAnchors.add(anchor);
      }
      queue.push({file: file, fields: fields || {}, fromPanel: !!fromPanel,
                  editor: editor, anchor: anchor});
    });
    uploadNext();
  }

  var insertWarning = createMessage('attachment-dnd-status error');
  if (comment)
    comment.after(insertWarning);

  // Track the original insertion point without putting placeholders in the
  // draft. An edit before it shifts it; typing at it stays after the image.
  function syncPasteAnchors(hint) {
    var value = comment.value;
    if (pasteAnchors.size && value !== pasteValue) {
      var start = 0;
      var oldEnd = pasteValue.length;
      var newEnd = value.length;
      // Start at the actual edit if known, including insertion into a run
      // of identical characters. Programmatic changes use the common prefix.
      var prefixEnd = hint === undefined ? Infinity : hint;
      while (start < Math.min(oldEnd, newEnd, prefixEnd) &&
             pasteValue[start] === value[start])
        start++;
      var shorter = Math.min(oldEnd, newEnd);
      var suffix = 0;
      var suffixLimit = hint === undefined ? shorter : shorter - start;
      while (suffix < suffixLimit &&
             pasteValue[oldEnd - suffix - 1] === value[newEnd - suffix - 1])
        suffix++;
      var shift = newEnd - oldEnd;
      var rightEnd = oldEnd - Math.min(suffix, shorter - start);
      var alternativeStart = shorter - suffix;
      function moved(offset, from, to) {
        return offset <= from ? offset : offset >= to ? offset + shift : from;
      }
      pasteAnchors.forEach(function(anchor) {
        var next = moved(anchor.offset, start, rightEnd);
        // Without an edit position, repeated text can make two locations
        // equally plausible. Keep the attachment, but don't guess the tag.
        if (hint === undefined && alternativeStart < start &&
            next !== moved(anchor.offset, alternativeStart, oldEnd - suffix))
          anchor.ambiguous = true;
        anchor.offset = next;
        anchor.edited = true;
      });
    }
    pasteValue = pasteAnchors.size ? value : "";
  }

  function releasePasteAnchor(anchor) {
    if (anchor)
      pasteAnchors.delete(anchor);
    if (!pasteAnchors.size)
      pasteValue = "";
  }

  function insertUploadedFile(editor, result, anchor) {
    var observer, timer, settled = false;
    function settle(shouldInsert) {
      if (settled)
        return;
      settled = true;
      clearTimeout(timer);
      compositionWaiters.delete(tryInsert);
      if (observer)
        observer.disconnect();
      try {
        if (!shouldInsert || !editor.isConnected || editor.disabled)
          throw new Error();
        var ext = result.filename.split('.').pop().toLowerCase();
        result.image = cfg.image_extensions.indexOf(ext) !== -1 &&
                       result.filename.indexOf('.') !== -1;
        if (anchor) {
          syncPasteAnchors();
          if (anchor.ambiguous)
            throw new Error();
        }
        // The listener in the ticket view reports what it has inserted. An
        // exception in the listener doesn't propagate to this function.
        var detail = {result: result, offset: anchor && anchor.offset,
                      edited: anchor && anchor.edited};
        inserting = true;
        try {
          editor.dispatchEvent(
            new CustomEvent('trac:attachment-uploaded', {detail: detail}));
        } finally {
          inserting = false;
        }
        var insertion = detail.insertion;
        if (!insertion)
          throw new Error();
        if (anchor) {
          // Include other images pasted at the same point, in upload order.
          pasteAnchors.forEach(function(other) {
            if (other.offset >= insertion.start)
              other.offset += insertion.length;
          });
          pasteValue = editor.value;
        }
      } catch (e) {
        insertWarning.textContent =
          _("Attached %(file)s, but could not insert it. Use the attachment menu to insert it without uploading again.",
            {file: result.filename});
        Trac.toggle(insertWarning, true);
      } finally {
        releasePasteAnchor(anchor);
        pendingInsertions--;
      }
    }

    function canInsert() {
      return !editor.readOnly && (!anchor || !composition);
    }
    function tryInsert() {
      if (canInsert())
        settle(true);
    }
    if (canInsert()) {
      settle(true);
      return;
    }
    // Wait for a format switch or IME confirmation, but release submission
    // if the editor cannot be changed. The uploaded file remains attached.
    try {
      if (anchor)
        compositionWaiters.add(tryInsert);
      observer = new MutationObserver(tryInsert);
      observer.observe(editor, {attributes: true, attributeFilter: ['readonly']});
      timer = setTimeout(function() { settle(false); }, 5000);
    } catch (e) {
      settle(false);
    }
  }

  if (comment) {
    comment.addEventListener('compositionstart', function() {
      syncPasteAnchors();
      composition = {offset: comment.selectionStart};
    });
    comment.addEventListener('compositionend', function() {
      var ended = composition;
      // The final input event can follow compositionend.
      setTimeout(function() {
        if (ended !== composition)
          return;
        composition = undefined;
        syncPasteAnchors(ended && ended.offset);
        compositionWaiters.forEach(function(resume) { resume(); });
      }, 0);
    });
    comment.addEventListener('beforeinput', function(event) {
      if (!pasteAnchors.size || composition || event.isComposing)
        return;
      syncPasteAnchors();
      var type = event.inputType || "";
      var deleting = type.indexOf("delete") === 0;
      backwardDelete = deleting && type.endsWith("Backward") &&
                       comment.selectionStart === comment.selectionEnd;
      inputStart = deleting || type.indexOf("insert") === 0 ?
                   comment.selectionStart : undefined;
    });
    comment.addEventListener('input', function(event) {
      // insertUploadedFile() moves the anchors for its own insertion.
      if (inserting)
        return;
      if (pasteAnchors.size && !composition && !event.isComposing)
        syncPasteAnchors(backwardDelete ? comment.selectionStart : inputStart);
      inputStart = undefined;
      backwardDelete = false;
    });
    comment.addEventListener('paste', function(event) {
      if (comment.disabled || comment.readOnly || cfg.max_size === 0 ||
          composition)
        return;
      var files = window.tracGetPastedAttachmentImages(event, cfg.image_extensions);
      if (!files.length)
        return;
      event.preventDefault();
      syncPasteAnchors();
      pasteValue = comment.value;
      enqueue(files, null, false, comment, comment.selectionStart);
    });
  }

  if (comment && comment.form) {
    comment.form.addEventListener('submit', function(event) {
      if (pendingInsertions) {
        event.preventDefault();
        event.stopImmediatePropagation();
        Trac.enableSubmit(comment.form);
        showNotice(_("Wait until the files have been attached."), false);
      }
    }, true);
  }

  function uploadNext() {
    if (uploading)
      return;
    var entry = queue.shift();
    if (!entry) {
      finish();
      return;
    }
    var file = entry.file;
    uploading = true;
    var total = succeeded + failures.length + queue.length + 1;
    var index = succeeded + failures.length + 1;
    var label = _("Uploading %(file)s (%(index)s of %(total)s)", {
      file: file.name, index: index, total: total});

    // Prepare one file at a time in drop order. Keep the original File
    // for panel retries, and reserve the comment insertion until settled.
    Promise.resolve().then(function() {
      var oversized = cfg.max_size > 0 && file.size > cfg.max_size;
      // Only image pastes and direct drops on the comment are inline. Preserve
      // full resolution for ordinary uploads that fit the size limit.
      var inline = entry.editor && cfg.max_size !== 0;
      if ((oversized || inline) && /\.(?:jpe?g|png)$/i.test(file.name) &&
          window.tracOptimizeAttachmentImage) {
        showNotice(_("Optimizing image…"), false);
        return window.tracOptimizeAttachmentImage(file, {
          maxBytes: cfg.max_size, maxSide: inline ? 1920 : undefined
        });
      }
      return file;
    }).catch(function() {
      return file;
    }).then(function(prepared) {
      if (!(prepared instanceof File) || !prepared.size ||
          prepared.name !== file.name)
        prepared = file;
      if (cfg.max_size >= 0 && prepared.size > cfg.max_size) {
        failures.push(_("File exceeds the maximum attachment size") +
                      ': ' + file.name);
        if (entry.fromPanel)
          panelFailed = true;
        uploadFinished(entry, false);
        return;
      }
      showNotice(label, false);
      var progress = document.createElement('progress');
      progress.max = 100;
      progress.value = 0;
      statusBox.append(progress);
      sendUpload(entry, prepared, progress);
    }).catch(function() {
      // FormData construction or XHR setup can fail before onloadend.
      if (entry.finished)
        return;
      if (entry.fromPanel)
        panelFailed = true;
      failures.push(file.name + ': ' + _("Upload failed"));
      uploadFinished(entry, false);
    });
  }

  function uploadFinished(entry, attached) {
    if (entry.finished)
      return;
    entry.finished = true;
    if (entry.editor && !attached) {
      releasePasteAnchor(entry.anchor);
      pendingInsertions--;
    }
    uploading = false;
    uploadNext();
  }

  function sendUpload(entry, file, progress) {
    var form = new FormData();
    form.append('__FORM_TOKEN', cfg.token);
    form.append('action', 'new');
    form.append('attachment_dnd', '1');
    Object.keys(entry.fields).forEach(function(name) {
      form.append(name, entry.fields[name]);
    });
    form.append('attachment', file, file.name);

    var xhr = new XMLHttpRequest();
    xhr.open('POST', cfg.href, true);
    xhr.setRequestHeader('X-Requested-With', 'XMLHttpRequest');
    if (entry.editor)
      xhr.timeout = 120000;
    xhr.upload.onprogress = function(event) {
      if (event.lengthComputable)
        progress.value = Math.round(event.loaded * 100 / event.total);
    };
    var attached = false;
    xhr.onload = function() {
      var result = null;
      try {
        result = JSON.parse(xhr.responseText);
      } catch (e) {
        result = null;
      }
      if (xhr.status === 200 && result && result.ok) {
        succeeded++;
        if (file !== entry.file)
          optimized.push(_("Optimized %(file)s (%(before)s → %(after)s bytes).",
                           {file: file.name, before: entry.file.size,
                            after: file.size}));
        if (entry.editor && result.href && result.raw_href) {
          attached = true;
          insertUploadedFile(entry.editor, result, entry.anchor);
        }
        if (entry.fromPanel)
          panelDone.push(entry.file);
      } else {
        if (entry.fromPanel)
          panelFailed = true;
        failures.push(file.name + ': ' +
                      ((result && result.message) ||
                       _("Upload failed")));
      }
    };
    xhr.onerror = function() {
      if (entry.fromPanel)
        panelFailed = true;
      failures.push(file.name + ': ' + _("Network error"));
    };
    xhr.ontimeout = function() {
      if (entry.fromPanel)
        panelFailed = true;
      failures.push(file.name + ': ' +
                    _("Upload timed out. Check the attachment list before retrying."));
    };
    xhr.onloadend = function() {
      uploadFinished(entry, attached);
    };
    try {
      xhr.send(form);
    } catch (e) {
      xhr.onerror();
      xhr.onloadend();
    }
  }

  function finish() {
    if (failures.length) {
      showNotice(failures.join('\n'), true);
    } else {
      showNotice(_("Attached %(count)s file(s)", {count: succeeded}), false);
      noticeTimer = setTimeout(function() { Trac.toggle(statusBox, false); }, 3000);
    }
    if (optimized.length)
      statusBox.append(document.createTextNode('\n' + optimized.join('\n')));
    optimized = [];
    if (succeeded) {
      refreshList();
    }
    if (panelUsed) {
      setPanelBusy(false);
      if (panelFailed)
        keepUnsentFiles();
      else
        closePanel(true);
    }
    succeeded = 0;
    failures = [];
    panelUsed = panelFailed = false;
    panelDone = [];
  }

  // Replace the attachments (list and download link) with the fresh ones
  // from the server. The heading node and the upload forms are kept, so
  // that the folding handler stays bound and the panel keeps its state.
  function isUploadForm(node) {
    return node.nodeType === 1 &&
           (node.id === 'attachfile' ||
            node.matches('form.attachfile-inline'));
  }

  function applyFreshList(html) {
    var doc = new DOMParser().parseFromString(html, 'text/html');
    var fresh = doc.getElementById('attachments');
    var freshList = fresh && fresh.querySelector('div.attachments');
    var freshCount = fresh && fresh.querySelector('h3 .trac-count');
    var currentList = target.querySelector(':scope > div.attachments');
    var anchor = currentList && document.getElementById('attachfile');
    if (!freshList || !freshCount || !anchor || anchor.parentNode !== currentList)
      return false;
    Array.from(currentList.childNodes).forEach(function(node) {
      if (!isUploadForm(node))
        currentList.removeChild(node);
    });
    Array.from(freshList.childNodes).forEach(function(node) {
      if (!isUploadForm(node))
        currentList.insertBefore(document.importNode(node, true), anchor);
    });
    var freshButton = freshList.querySelector('#attachfilebutton');
    var button = document.getElementById('attachfilebutton');
    if (freshButton && button)
      button.value = freshButton.value;
    target.querySelectorAll(':scope > h3 .trac-count').forEach(function(count) {
      count.textContent = freshCount.textContent;
    });
    return true;
  }

  // Don't send X-Requested-With: the ordinary ticket navigation returns a
  // preview fragment for that header.
  function refreshList() {
    if (refreshRequest)
      refreshRequest.abort();
    var controller = new AbortController();
    var request = refreshRequest = controller;
    fetch(cfg.refresh_href || window.location.href, {
      credentials: 'same-origin',
      cache: 'no-store',
      signal: controller.signal
    }).then(function(response) {
      if (!response.ok)
        throw new Error(response.status);
      return response.text();
    }).then(function(html) {
      if (applyFreshList(html))
        Trac.toggle(refreshWarning, false);
      else
        showRefreshWarning();
    }).catch(function(error) {
      if (!error || error.name !== 'AbortError')
        showRefreshWarning();
    }).then(function() {
      if (refreshRequest === request)
        refreshRequest = null;
    });
  }

  function showRefreshWarning() {
    refreshWarning.textContent =
      _("Could not refresh the attachment list. Reload the page to update it.");
    Trac.toggle(refreshWarning, true);
  }

  // Never let the browser open a file that is dropped outside the zone
  // Inline upload panel opened by the "Attach file" button. The panel lives
  // in the attachment list, which is replaced after an upload, so the
  // handlers are delegated from the stable #attachments element.
  function panel() {
    return target.querySelector('form.attachfile-inline');
  }

  // After a partial failure, leave only the files that were not uploaded
  // selected, so that sending the panel again does not duplicate them.
  function keepUnsentFiles() {
    var form = panel();
    var input = form && form.querySelector('input[type=file]');
    if (!input || !panelDone.length)
      return;
    try {
      var transfer = new DataTransfer();
      Array.from(input.files).forEach(function(file) {
        if (panelDone.indexOf(file) === -1)
          transfer.items.add(file);
      });
      input.files = transfer.files;
    } catch (e) {
      // keep the selection as it is
    }
  }

  // While files from the panel are being uploaded the panel is locked, so
  // that it cannot be submitted twice, edited or reset; the completion
  // handling then always applies to the form as it was submitted.
  var panelBusy = false;

  function setPanelBusy(busy) {
    panelBusy = busy;
    var form = panel();
    if (form)
      form.querySelectorAll('input, select, textarea, button')
        .forEach(function(control) { control.disabled = busy; });
  }

  function closePanel(reset) {
    var form = panel();
    if (!form)
      return;
    if (reset)
      form.reset();
    form.hidden = true;
  }

  target.addEventListener('click', function(event) {
    if (event.target.closest('.attachfile-cancel'))
      closePanel(true);
  });

  target.addEventListener('submit', function(event) {
    var form = panel();
    if (!form)
      return;  // fall back to the separate attachment page
    if (event.target.id === 'attachfile') {
      event.preventDefault();
      form.hidden = !form.hidden;
      if (!form.hidden)
        form.querySelector('input[type=file]').focus();
      return;
    }
    if (event.target !== form)
      return;
    event.preventDefault();
    if (panelBusy)
      return;
    var files = form.elements['attachment'].files;
    if (!files || !files.length) {
      showNotice(_("No file uploaded"), true);
      return;
    }
    var fields = {};
    ['description', 'author'].forEach(function(name) {
      if (form.elements[name])
        fields[name] = form.elements[name].value;
    });
    if (form.elements['replace'] && form.elements['replace'].checked)
      fields['replace'] = 'on';
    setPanelBusy(true);
    enqueue(files, fields, true);
  });

  // The file input of the inline panel, if `node` is it or its label
  function fileFieldAt(node) {
    if (node.nodeType !== Node.ELEMENT_NODE)
      node = node.parentElement;  // Firefox can report a text node
    if (node.matches('input[type=file]'))
      return node;
    var label = node.closest('form.attachfile-inline label');
    return label && label.querySelector('input[type=file]');
  }

  ['dragover', 'drop'].forEach(function(type) {
    window.addEventListener(type, function(event) {
      if (hasFiles(event))
        event.preventDefault();
    });
  });

  zone.addEventListener('dragenter', function(event) {
    if (!hasFiles(event))
      return;
    event.preventDefault();
    dragDepth++;
    setActive(true);
  });
  zone.addEventListener('dragover', function(event) {
    if (!hasFiles(event))
      return;
    event.preventDefault();
    event.dataTransfer.dropEffect = 'copy';
  });
  zone.addEventListener('dragleave', function(event) {
    if (!hasFiles(event))
      return;
    dragDepth--;
    if (dragDepth <= 0) {
      dragDepth = 0;
      setActive(false);
    }
  });
  zone.addEventListener('drop', function(event) {
    if (!hasFiles(event))
      return;
    event.preventDefault();
    dragDepth = 0;
    setActive(false);
    var files = event.dataTransfer.files;
    if (!files || !files.length)
      return;
    // Dropped on the file field of the inline panel: only select the
    // files; they are uploaded with the other fields by "Add attachment".
    var input = fileFieldAt(event.target);
    if (input) {
      if (input.disabled)
        return;
      input.files = files;
      input.dispatchEvent(new Event('change', {bubbles: true}));
      return;
    }
    if (event.target === comment && !comment.disabled && !comment.readOnly)
      enqueue(files, null, false, comment);
    else
      enqueue(files);
  });
});
