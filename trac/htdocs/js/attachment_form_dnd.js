/* Copyright (c) 2026 update it, Inc. All rights reserved.
 *
 * This program and the accompanying materials are made available under the
 * terms of the Modified BSD License which accompanies this distribution in
 * COPYING and is available at https://trac.edgewall.org/wiki/TracLicense.
 */

/* Drag-and-drop file selection for the "Add Attachment" page.
 *
 * A file dropped anywhere on the page is put into the file input of the
 * attachment form, as if it had been chosen with the file dialog. The form
 * is not submitted automatically. Dropping a file outside the page content
 * never makes the browser open it.
 */
Trac.ready(function() {
  var form = document.getElementById('attachment');
  var input = form && form.querySelector('input[type=file][name=attachment]');
  if (!input)
    return;

  var zone = document.getElementById('content') || document.body;
  var dragDepth = 0;
  var hint = document.createElement('p');
  hint.className = 'attachment-dnd-hint';
  hint.textContent = _("Drop a file here to select it");
  Trac.toggle(hint, false);
  form.prepend(hint);

  var limit = parseInt(input.getAttribute('data-max-size'), 10);
  if (limit > 0 && window.tracOptimizeAttachmentImage && window.DataTransfer) {
    var submit = form.querySelector('input.trac-disable-on-submit');
    var status = document.createElement('p');
    status.className = 'attachment-dnd-status';
    status.setAttribute('role', 'status');
    Trac.toggle(status, false);
    input.closest('label').after(status);
    var selected, working = false;

    function prepare() {
      if (working || !selected)
        return;
      working = true;
      var file = selected;
      window.tracOptimizeAttachmentImage(file, {maxBytes: limit})
        .then(function(copy) {
          if (selected !== file || input.files[0] !== file)
            return;
          if (copy === file || !copy.size || copy.size > limit)
            throw new Error();
          var transfer = new DataTransfer();
          transfer.items.add(copy);
          input.files = transfer.files;
          if (!input.files.length || input.files[0].size !== copy.size)
            throw new Error();
          selected = null;
          submit.disabled = false;
          status.textContent =
            _("An optimized copy of %(file)s will be uploaded (%(before)s → %(after)s bytes).",
              {file: file.name, before: file.size, after: copy.size});
        }).catch(function() {
          if (selected === file)
            status.textContent = _("File exceeds the maximum attachment size");
        }).finally(function() {
          working = false;
          if (selected !== file)
            prepare();
        });
    }

    input.addEventListener('change', function() {
      selected = null;
      Trac.toggle(status, false);
      status.textContent = '';
      var file = input.files && input.files[0];
      if (!file || file.size <= limit || !/\.(?:jpe?g|png)$/i.test(file.name))
        return;
      selected = file;
      status.textContent = _("Optimizing image…");
      Trac.toggle(status, true);
      // trac.js also toggles this button in a change handler.
      Promise.resolve().then(function() {
        if (selected) {
          submit.disabled = true;
          prepare();
        }
      });
    });

    form.addEventListener('submit', function(event) {
      if (!selected)
        return;
      if (event.submitter && event.submitter.name === 'cancel') {
        selected = null;
        input.disabled = true;  // Cancel must not send an oversized original.
        return;
      }
      event.preventDefault();
      event.stopImmediatePropagation();
      Trac.enableSubmit(form);
    }, true);
  }

  function hasFiles(event) {
    var types = event.dataTransfer && event.dataTransfer.types;
    return !!types && Array.prototype.indexOf.call(types, 'Files') !== -1;
  }

  function setActive(active) {
    zone.classList.toggle('attachment-dnd-active', active);
    Trac.toggle(hint, active);
  }

  // Never let the browser open a file that is dropped outside the zone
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
    // The input accepts a single file: use the first one
    try {
      var transfer = new DataTransfer();
      transfer.items.add(files[0]);
      input.files = transfer.files;
    } catch (e) {
      input.files = files;
    }
    input.dispatchEvent(new Event('change', {bubbles: true}));
  });
});
