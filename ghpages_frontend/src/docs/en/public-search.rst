Offer search to signed-out users
================================

This guide explains how to offer Trac search to visitors who are not logged in.
The ``public`` search mode is optional; it is not part of a new installation or a migration from upstream Trac 1.6.x.
Complete the standard procedure and check existing view permissions before configuring it for individual projects.

Public search mode and search permissions
-----------------------------------------

The default ``legacy`` mode keeps the existing permission-based search behavior. It does not apply public-mode filters, but does not disable anonymous search either.
The `new installation guide <install.html>`__ removes the initial ``SEARCH_VIEW`` grant from ``anonymous`` while keeping search available to authenticated users.
`Migration from upstream Trac 1.6.x <migration-1.6.html>`__ preserves existing permissions: if ``anonymous`` had ``SEARCH_VIEW`` before migration, anonymous search continues in ``legacy`` mode.

``public`` restricts searchable resources and input for signed-out users; it does not grant any permissions.
Searching requires ``SEARCH_VIEW`` and permission to view the data. Existing permissions are also checked for each result.
For example, to offer ticket-only search, distinguish these three settings:

- ``SEARCH_VIEW`` for ``anonymous`` allows access to the search page. This alone does not show the ticket checkbox.
- ``anonymous_search_filters = ticket`` restricts anonymous search to tickets. It does not grant permission to view them.
- ``TICKET_VIEW`` for ``anonymous`` is the view permission required for the ticket checkbox. View permission is also checked for each ticket in the results.

Excluding a resource from search results does not change access through its direct URL. These filters do not apply to ticket listings or reports either.
Protect private data through view permissions on the data and resources, not through search settings.

1. Check the target and existing permissions
--------------------------------------------

Check the release notes or source for your wheel version to confirm it includes this feature. Adding these settings to an earlier release does not enable filtering.
Test first in an environment with the same version and authentication setup as production.
Back up the project's ``conf/trac.ini`` and record its current permission rules.

The example below uses the single project in the `installation guide <install.html>`__.
Adjust the application and project paths, and run the commands as the OS user that runs Trac.

.. code-block:: sh

   cd ~/udi-custom-trac
   E="$PWD/project"
   uv run --no-project trac-admin "$E" permission list anonymous

Omit the final ``anonymous`` to list all rules, including group inheritance. After applying the settings, also check individual page and ticket permission policies in a browser.

2. Configure which resources are searchable
-------------------------------------------

Add the settings to the project's ``conf/trac.ini``, using the existing ``[search]`` section if present.
This first example makes only Wiki pages that are already visible to signed-out users searchable.

.. code-block:: ini

   [search]
   anonymous_search_mode = public
   anonymous_search_filters = wiki

``anonymous_search_filters`` accepts the built-in sources ``wiki`` (``WIKI_VIEW``), ``ticket`` (``TICKET_VIEW``), ``milestone`` (``MILESTONE_VIEW``), and ``changeset`` (``CHANGESET_VIEW``).
Separate multiple sources with commas. Plugin search sources are not used.
Unknown names cause a configuration error; leaving the list empty disables search for signed-out users.
Wiki and milestone searches may also include attachments that the user has permission to view.

To make tickets searchable as well, replace the filter in the same ``[search]`` section and set any exclusions you need.

.. code-block:: ini

   anonymous_search_filters = wiki, ticket
   anonymous_ticket_excluded_statuses = closed
   anonymous_ticket_excluded_resolutions = duplicate

This example excludes tickets and their attachments if the current status is ``closed`` **or** the resolution is ``duplicate``.
This applies even if the match occurs in a description, comment, or custom field.
For tickets with an empty resolution only the status is considered. Use values that match your workflow.

In public mode for signed-out users, a query may contain up to 256 characters and 8 words; at least one word must be at least ``min_query_length`` characters long.
Results are limited to 10 pages and 100 items. Exceeding the character, word or page limit returns HTTP 400.
Quickjump (opening a page directly based on the input) and saving selected filters in the session are disabled.
Search behavior for authenticated users is unchanged.

3. Apply the settings and test while signed out
-----------------------------------------------

Apply the configuration first. With the `standard systemd setup <install.html>`__, the OS administrator runs ``sudo systemctl restart trac.service``.
Only if signed-out users lack ``SEARCH_VIEW`` and you have decided to allow public search, grant it as follows.
Do not broaden view permissions other than ``SEARCH_VIEW`` just to enable search.

.. code-block:: sh

   uv run --no-project trac-admin "$E" permission add anonymous SEARCH_VIEW

- In a browser without login credentials, search for test data that can be public. Check that only the intended search sources appear and that inaccessible data and excluded tickets or attachments do not show up in results, counts, or pagination.
- Whether an excluded ticket can be opened directly should match your site's access policy. Separately verify that private tickets and attachments cannot be viewed even by direct URL.
- As an ordinary authenticated user, check that your usual search sources and results are unchanged.

If the ticket checkbox is missing or there are no results, use the troubleshooting steps below.

Troubleshoot a missing ticket checkbox or empty results
-------------------------------------------------------

Use a browser without login credentials and check the symptom that applies:

- **Search returns Forbidden (403):** check that ``anonymous`` has ``SEARCH_VIEW`` in the target project.
- **Search opens but there is no Tickets checkbox:** confirm both that ``anonymous_search_filters`` contains ``ticket`` and that ``anonymous`` has ``TICKET_VIEW``.
  Use ``permission list anonymous`` from step 1 to inspect permissions without changing them. If both are set but the checkbox is missing,
  verify that the project you opened in the browser is the same one whose ``conf/trac.ini`` and permission list you checked.
- **Tickets is available but no matches appear:** select the checkbox and search for a term at least ``min_query_length`` characters long that occurs in a test ticket you intend to expose.
  Verify that a signed-out user can view the ticket and that its status or resolution does not match an exclusion.

.. warning::

   ``TICKET_VIEW`` is not a search-only permission. Granting it also allows tickets to be opened directly, subject to existing ticket permission policies.
   Decide which tickets can be public before granting it; do not give it unconditionally to ``anonymous`` merely to display the checkbox.

Monitor or stop public search
-----------------------------

The display limit does not limit the work done by the database.
Before making search public, rate-limit search requests at the entry point (for example Apache or your reverse proxy).
Afterward, monitor response times, errors and the number of times the limit is applied.
If using client IP addresses behind a proxy, record the real IP using only information from trusted intermediaries.
Per-IP limits can affect multiple users on a shared connection. For an Apache and fail2ban example, see the `bundled TracSearch page <https://github.com/updateit-co-jp/editroom-tracmoon/blob/main/trac/wiki/default-pages/TracSearch>`__.

To stop signed-out users from searching, remove ``SEARCH_VIEW`` from ``anonymous`` before switching back to ``legacy``.
Switching to ``legacy`` first can broaden the search surface for signed-out users.
Authenticated users inherit ``anonymous`` permissions, so first check that the appropriate authenticated group has ``SEARCH_VIEW`` if it needs continued search access.

For a permission granted directly to ``anonymous``:

.. code-block:: sh

   uv run --no-project trac-admin "$E" permission remove anonymous SEARCH_VIEW
   uv run --no-project trac-admin "$E" permission list anonymous

If the permission still comes from a group, review the rule that supplies it.
Verify that signed-out users cannot search before changing back to ``anonymous_search_mode = legacy`` if needed and applying the configuration.
