Add SVN revision links to ticket comments
=========================================

This optional feature is specific to Trac Moon. Start a Subversion commit message with a ticket number, for example ``#123: Update the guide``,
and a comment linking to the revision (for example ``r456``) is added to ticket #123.
The feature does not change the ticket's status or resolution.

**Disabled by default.** Do not enable it as part of a new installation or migration from upstream Trac 1.6.x. Configure it only for projects that need it.

1. Check the version and SVN integration
----------------------------------------

The current release includes automatic revision comments and MySQL support.
Get it from the `downloads section <index.html#download>`__.

Register the SVN repository in Trac and check that its SVN ``post-commit`` hook can call ``trac-admin <environment> changeset added <repository> <revision>``.
Implicit synchronization when a user opens the repository in a browser is not enough to trigger the feature.

If your existing hook already calls ``changeset added``, keep using it. If adding a hook, here is an example for Unix ``hooks/post-commit``:

.. code-block:: sh

   #!/bin/sh
   /home/trac/udi-custom-trac/.venv/bin/trac-admin \
     /home/trac/udi-custom-trac/project changeset added "$1" "$2"

Adjust the two paths to your virtual environment and Trac environment. SVN passes the repository path as ``"$1"`` and revision number as ``"$2"``.
If the path does not match the registered repository, replace ``"$1"`` with the registered Trac repository name (``"(default)"`` for the default repository).
Make the hook executable and ensure its OS user can access the Trac environment and database. Do not overwrite other steps in an existing hook.

2. Configure the project
------------------------

Back up the project's ``conf/trac.ini`` and set the options below. Add to existing sections of the same name rather than creating duplicates.

.. code-block:: ini

   [components]
   tracopt.ticket.commit_updater.* = enabled

   [ticket]
   svn_commit_prefix_comment = true

If CommitTicketUpdater is already enabled, change only the ``[ticket]`` setting.
The SVN commit author must have ``TICKET_APPEND`` permission on the target ticket, even when ``commit_ticket_update_check_perms = false``.
Email notifications follow your existing ``commit_ticket_update_notify`` setting.

3. Verify with a test ticket
----------------------------

#. Create a test ticket and start a new SVN commit message with its actual ticket number, for example ``#123: Check automatic comments``.
#. Open the ticket. Check that exactly one comment with the revision link was added and that the status is unchanged.
#. If no comment appears, check that the hook ran ``changeset added`` successfully, then the Trac log, the repository mapping, and the commit author's permissions, in that order.

Only the first ticket number at the very start of the message is considered. Neither ``Work notes #123`` nor ``#123abc`` qualifies.
Git, automatic import of past revisions, and adding comments by editing a commit message are unsupported.
If the upstream Trac ``Refs #123`` or ``Fixes #123`` handling targets the same ticket, it takes precedence; no duplicate automatic comment is added.

Disable automatic comments
--------------------------

Set ``svn_commit_prefix_comment`` back to ``false`` in ``[ticket]``.
This stops only new comments from this feature. Existing comments remain, and SVN synchronization and any configured ``Refs`` or ``Fixes`` behavior are unchanged.
