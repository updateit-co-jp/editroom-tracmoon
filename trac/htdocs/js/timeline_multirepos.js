/* Copyright (C) 2003-2026 Edgewall Software
 * Copyright (c) 2026 update it, Inc. All rights reserved.
 *
 * This program and the accompanying materials are made available under the
 * terms of the Modified BSD License which accompanies this distribution in
 * COPYING and is available at https://trac.edgewall.org/wiki/TracLicense.
 */

(function() {
  function init() {
    var form = document.querySelector('.timeline #prefs');
    if (!form) return;
    var changesets = form.querySelector('input[name="changeset"]');
    var repos = Array.from(form.querySelectorAll('input[name^="repo-"]'));
    // All repositories may be hidden or unavailable to this user.
    if (!changesets || !repos.length) return;

    var show = _("Show all repositories");
    var hide = _("Hide all repositories");
    var expander = document.createElement('span');
    expander.className = 'expander';
    changesets.after(expander);

    function setExpanded(expanded) {
      repos.forEach(function(repo) {
        repo.parentElement.style.display = expanded ? '' : 'none';
      });
      expander.classList.toggle('expanded', expanded);
      expander.title = expanded ? hide : show;
    }

    function toggle() {
      setExpanded(!expander.classList.contains('expanded'));
    }

    function updateChangesets() {
      var count = repos.filter(function(repo) { return repo.checked; }).length;
      changesets.checked = count === repos.length;
      changesets.indeterminate = count > 0 && count < repos.length;
    }

    expander.addEventListener('click', function(event) {
      // A click inside the label must not also change the selection.
      event.preventDefault();
      event.stopPropagation();
      toggle();
    });
    changesets.addEventListener('keydown', function(event) {
      if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
        event.preventDefault();
        toggle();
      }
    });
    changesets.addEventListener('click', function() {
      repos.forEach(function(repo) { repo.checked = changesets.checked; });
    });
    repos.forEach(function(repo) {
      repo.addEventListener('click', updateChangesets);
    });

    setExpanded(false);
    updateChangesets();
  }

  if (document.readyState === 'loading')
    document.addEventListener('DOMContentLoaded', init, {once: true});
  else
    init();
})();
