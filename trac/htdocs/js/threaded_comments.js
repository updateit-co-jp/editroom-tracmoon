/* Copyright (C) 2003-2026 Edgewall Software
 * Copyright (c) 2026 update it, Inc. All rights reserved.
 *
 * This program and the accompanying materials are made available under the
 * terms of the Modified BSD License which accompanies this distribution in
 * COPYING and is available at https://trac.edgewall.org/wiki/TracLicense.
 */

/* Threaded ticket comments
   ========================

   See the #prefs form in ticket.html.

   We have three mutually exclusive orders, 'newest' first, 'oldest'
   first and 'threaded'.  In addition, changes without comments can be
   filtered out.

   When switching to 'threaded', the changes without comments must be
   shown again as they can also have a follow-up. After appending
   eventual children, they must be hidden again and `:has(.comment)`
   will now take into account the threaded comments in
   children. Likewise, when switching away from 'threaded' to a linear
   order, the changes without comments need to be hidden again.
 */
Trac.ready(() => {
  const form = document.getElementById("prefs");
  const changelog = document.getElementById("changelog");
  const orders = Array.from(
    form.querySelectorAll("input[name='trac-comments-order']"));
  const showPropChanges =
    document.getElementById("trac-show-property-changes-toggle");
  const showComments = document.getElementById("trac-show-comments-toggle");
  let comments = [];
  let order = null;

  function getChanges() {
    return Array.from(document.querySelectorAll("div.change"));
  }

  // "Show property changes" control
  function applyShowPropertyChanges() {
    for (const change of getChanges()) {
      // Never hide the new changes and attachments. Only hide completely
      // the other changes if they have no comments.
      const keep = showPropChanges.checked ||
                   change.classList.contains("trac-new") ||
                   change.querySelector(".trac-field-attachment");
      if (keep) {
        if (showPropChanges.checked) {
          Trac.toggle(change.querySelectorAll(".changes"), true);
          Trac.toggle(change, true);
        }
      } else {
        Trac.toggle(change.querySelectorAll(".changes"), false);
        if (!change.querySelector(".comment"))
          Trac.toggle(change, false);
      }
    }
  }

  // "Show comments" control
  function applyShowComments() {
    Trac.toggle("#changelog .comment, #changelog .trac-lastedit",
                showComments.checked);
  }

  // "Oldest first", "Newest first", and "Threaded", the comments order controls
  window.applyCommentsOrder = function(newOrder) {
    orders.forEach(input => { input.checked = input.value === newOrder; });
    applyOrder(newOrder);
  };

  function toggleReplyLinks(visible) {
    for (const comment of comments)
      Trac.toggle(comment.querySelectorAll(".trac-in-reply-to, .trac-follow-ups"),
                  visible);
  }

  function applyOrder(newOrder) {
    applyShowPropertyChanges();
    applyShowComments();
    order = newOrder;
    changelog.classList.toggle("trac-most-recent-first", order === "newest");
    if (order === "newest") {
      changelog.append(...getChanges().reverse());
    } else if (order === "threaded") {
      comments = getChanges();
      toggleReplyLinks(false);
      for (const comment of comments) {
        const children = Array.from(comment.querySelectorAll("a.follow-up"))
          .map(link => {
            const cnum = link.getAttribute("href").replace("#comment:", "");
            return document.querySelector(
              '[id^="trac-change-' + CSS.escape(cnum) + '-"]');
          }).filter(Boolean);
        if (!children.length)
          continue;
        const list = document.createElement("ul");
        list.className = "children";
        for (const child of children) {
          const item = document.createElement("li");
          item.className = "child";
          item.append(child);
          list.append(item);
        }
        comment.append(list);
      }
    }
  }

  function unapplyOrder() {
    if (order === "newest") {
      changelog.append(...getChanges().reverse());
    } else if (order === "threaded") {
      toggleReplyLinks(true);
      changelog.append(...comments);
      changelog.querySelectorAll("ul.children").forEach(list => list.remove());
    }
  }

  // Only propose "Threaded" if there are replies
  if (document.querySelector("a.follow-up"))
    Trac.toggle("#trac-threaded-toggle", true);
  else if (comments_prefs.comments_order == 'threaded')
    comments_prefs.comments_order = 'oldest';

  // Helper for saving preferences in user's session
  function savePrefs(key, value) {
    const data = {save_prefs: true, __FORM_TOKEN: form_token, [key]: value};
    fetch(form.getAttribute("action"), {
      method: "POST", body: new URLSearchParams(data),
      credentials: "same-origin",
      headers: {"X-Requested-With": "XMLHttpRequest"}
    }).catch(error => console.warn("Could not save the preference", error));
  }

  // Set "Show property changes" preference to the radio button
  showPropChanges.checked = comments_prefs.show_prop_changes == 'true';
  showPropChanges.addEventListener("click", () => {
    applyShowPropertyChanges();
    savePrefs('ticket_show_prop_changes', showPropChanges.checked);
  });

  // Set "Show comments" preference to the radio button
  showComments.checked = comments_prefs.show_comments == 'true';
  showComments.addEventListener("click", () => {
    applyShowComments();
    savePrefs('ticket_show_comments', showComments.checked);
  });

  // Apply comments order and "Show" preferences
  applyCommentsOrder(comments_prefs.comments_order);
  orders.forEach(input => {
    input.addEventListener("change", () => {
      unapplyOrder();
      applyOrder(input.value);
      savePrefs('ticket_comments_order', order);
    });
  });
});
