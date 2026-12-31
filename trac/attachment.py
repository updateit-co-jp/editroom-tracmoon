# -*- coding: utf-8 -*-
#
# Copyright (C) 2003-2026 Edgewall Software
# Copyright (C) 2003-2005 Jonas Borgström <jonas@edgewall.com>
# Copyright (C) 2005 Christopher Lenz <cmlenz@gmx.de>
# Copyright (c) 2026 update it, Inc.
# All rights reserved.
#
# This software is licensed as described in the file COPYING, which
# you should have received as part of this distribution. The terms
# are also available at https://trac.edgewall.org/wiki/TracLicense.
#
# This software consists of voluntary contributions made by many
# individuals. For the exact contribution history, see the revision
# history and logs, available at https://trac.edgewall.org/log/.
#
# Author: Jonas Borgström <jonas@edgewall.com>
#         Christopher Lenz <cmlenz@gmx.de>

from contextlib import closing, nullcontext
from datetime import datetime
from tempfile import TemporaryFile, mkdtemp
from uuid import uuid4
from zipfile import ZipFile, ZIP_DEFLATED
import filecmp
import hashlib
import json
import os
import re
import shutil
import stat

from trac.admin import AdminCommandError, IAdminCommandProvider, PrefixList, \
                       console_datetime_format, get_dir_list
from trac.attachment_storage import (
    AttachmentAccessError, AttachmentCompression, Stored, StorageTransition,
    candidate_fits, copy_sized, exchange_files, identity,
    opened_payload, prepared_upload, preserve_access,
    set_record, stat_identity, storage_path_exists, sync_dir)
from trac.config import BoolOption, IntOption
from trac.core import *
from trac.db.api import DatabaseManager
from trac.mimeview import *
from trac.perm import IPermissionPolicy, PermissionCache, PermissionError
from trac.resource import *
from trac.search import search_to_sql, shorten_result
from trac.util import content_disposition, create_zipinfo, file_or_std, \
                      get_reporter_id, normalize_filename
from trac.util.datefmt import datetime_now, format_datetime, \
                              from_utimestamp, http_date, localtz, \
                              to_datetime, to_utimestamp, utc
from trac.util.html import tag
from trac.util.text import exception_to_unicode, path_to_unicode, \
                           pretty_size, print_table, unicode_unquote
from trac.util.translation import _, tag_
from trac.web import HTTPBadRequest, IRequestHandler, RequestDone
from trac.web.chrome import (INavigationContributor, add_ctxtnav, add_link,
                             add_script, add_stylesheet, web_context,
                             add_warning)
from trac.web.href import Href
from trac.wiki.api import IWikiSyntaxProvider
from trac.wiki.formatter import format_to


class IAttachmentChangeListener(Interface):
    """Extension point interface for components that require
    notification when attachments are created, deleted, renamed
    or reparented.
    """

    def attachment_added(attachment):
        """Called when an attachment is added."""

    def attachment_deleted(attachment):
        """Called when an attachment is deleted."""

    def attachment_moved(attachment, old_parent_realm, old_parent_id,
                         old_filename):
        """Called when an attachment is moved."""


class IAttachmentManipulator(Interface):
    """Extension point interface for components that need to
    manipulate attachments.

    Unlike change listeners, a manipulator can reject changes being
    committed to the database."""

    def prepare_attachment(req, attachment, fields):
        """Not currently called, but should be provided for future
        compatibility."""

    def validate_attachment(req, attachment):
        """Validate an attachment after upload but before being stored
        in Trac environment.

        Must return a list of ``(field, message)`` tuples, one for
        each problem detected. ``field`` can be any of
        ``description``, ``username``, ``filename``, ``content``, or
        `None` to indicate an overall problem with the
        attachment. Therefore, a return value of ``[]`` means
        everything is OK."""


class ILegacyAttachmentPolicyDelegate(Interface):
    """Interface that can be used by plugins to seamlessly participate
       to the legacy way of checking for attachment permissions.

       This should no longer be necessary once it becomes easier to
       setup fine-grained permissions in the default permission store.
    """

    def check_attachment_permission(action, username, resource, perm):
        """Return the usual `True`/`False`/`None` security policy
           decision appropriate for the requested action on an
           attachment.

            :param action: one of ATTACHMENT_VIEW, ATTACHMENT_CREATE,
                                  ATTACHMENT_DELETE
            :param username: the user string
            :param resource: the `~trac.resource.Resource` for the
                             attachment. Note that when
                             ATTACHMENT_CREATE is checked, the
                             resource ``.id`` will be `None`.
            :param perm: the permission cache for that username and resource
            """


class AttachmentModule(Component):

    implements(IRequestHandler, INavigationContributor, IWikiSyntaxProvider,
               IResourceManager)

    realm = 'attachment'
    is_valid_default_handler = False

    change_listeners = ExtensionPoint(IAttachmentChangeListener)
    manipulators = ExtensionPoint(IAttachmentManipulator)

    CHUNK_SIZE = 4096

    max_size = IntOption('attachment', 'max_size', 262144,
        """Maximum allowed file size (in bytes) for attachments.""")

    max_zip_size = IntOption('attachment', 'max_zip_size', 2097152,
        """Maximum allowed total size (in bytes) for an attachment list to be
        downloadable as a `.zip`. Set this to -1 to disable download as
        `.zip`. (''since 1.0'')
        """)

    render_unsafe_content = BoolOption('attachment', 'render_unsafe_content',
                                       'false',
        """Whether attachments should be rendered in the browser, or
        only made downloadable.

        Pretty much any file may be interpreted as HTML by the browser,
        which allows a malicious user to attach a file containing cross-site
        scripting attacks.

        For public sites where anonymous users can create attachments it is
        recommended to leave this option disabled.
        """)

    # INavigationContributor methods

    def get_active_navigation_item(self, req):
        return req.args.get('realm')

    def get_navigation_items(self, req):
        return []

    # IRequestHandler methods

    def match_request(self, req):
        match = re.match(r'/(raw-|zip-)?attachment/([^/]+)(?:/(.*))?$',
                         req.path_info)
        if match:
            format, realm, path = match.groups()
            if format:
                req.args['format'] = format[:-1]
            req.args['realm'] = realm
            if path:
                req.args['path'] = path
            return True

    def process_request(self, req):
        parent_realm = req.args.get('realm')
        path = req.args.get('path')

        if not parent_realm or not path:
            raise HTTPBadRequest(_("Bad request"))
        if parent_realm == 'attachment':
            raise TracError(tag_("%(realm)s is not a valid parent realm",
                                 realm=tag.code(parent_realm)))

        parent_realm = Resource(parent_realm)
        action = req.args.get('action', 'view')
        if action == 'new':
            parent_id, filename = path.rstrip('/'), None
        else:
            last_slash = path.rfind('/')
            if last_slash == -1:
                parent_id, filename = path, ''
            else:
                parent_id, filename = path[:last_slash], path[last_slash + 1:]

        parent = parent_realm(id=parent_id)
        if not resource_exists(self.env, parent):
            raise ResourceNotFound(
                _("Parent resource %(parent)s doesn't exist",
                  parent=get_resource_name(self.env, parent)))

        # Link the attachment page to parent resource
        parent_name = get_resource_name(self.env, parent)
        parent_url = get_resource_url(self.env, parent, req.href)
        add_link(req, 'up', parent_url, parent_name)
        add_ctxtnav(req, _("Back to %(parent)s", parent=parent_name),
                    parent_url)

        if not filename:  # there's a trailing '/'
            if req.args.get('format') == 'zip':
                self._download_as_zip(req, parent)
            elif action != 'new':
                return self._render_list(req, parent)

        attachment = Attachment(self.env, parent.child(self.realm, filename))

        if req.method == 'POST':
            if action == 'new':
                if req.is_xhr and req.args.get('attachment_dnd') == '1':
                    self._do_save_xhr(req, attachment)  # always raises
                else:
                    data = self._do_save(req, attachment)
            elif action == 'delete':
                self._do_delete(req, attachment)
            else:
                raise HTTPBadRequest(_("Invalid request arguments."))
        elif action == 'delete':
            data = self._render_confirm_delete(req, attachment)
        elif action == 'new':
            data = self._render_form(req, attachment)
        else:
            data = self._render_view(req, attachment)

        add_stylesheet(req, 'common/css/code.css')
        return 'attachment.html', data

    # IWikiSyntaxProvider methods

    def get_wiki_syntax(self):
        return []

    def get_link_resolvers(self):
        yield 'raw-attachment', self._format_link
        yield 'attachment', self._format_link

    # Public methods

    def viewable_attachments(self, context):
        """Return the list of viewable attachments in the given context.

        :param context: the `~trac.mimeview.api.RenderingContext`
                        corresponding to the parent
                        `~trac.resource.Resource` for the attachments
        """
        parent = context.resource
        attachments = []
        for attachment in Attachment.select(self.env, parent.realm, parent.id):
            if 'ATTACHMENT_VIEW' in context.perm(attachment.resource):
                attachments.append(attachment)
        return attachments

    def attachment_data(self, context):
        """Return a data dictionary describing the list of viewable
        attachments in the current context.
        """
        attachments = self.viewable_attachments(context)
        parent = context.resource
        total_size = sum(attachment.size for attachment in attachments)
        new_att = parent.child(self.realm)
        return {'attach_href': get_resource_url(self.env, new_att,
                                                context.href),
                'download_href': get_resource_url(self.env, new_att,
                                                  context.href, format='zip')
                                 if total_size <= self.max_zip_size else None,
                'can_create': 'ATTACHMENT_CREATE' in context.perm(new_att),
                'attachments': attachments,
                'parent': context.resource}

    def get_history(self, start, stop, realm):
        """Return an iterable of tuples describing changes to attachments on
        a particular object realm.

        The tuples are in the form (change, realm, id, filename, time,
        description, author). `change` can currently only be `created`.

        FIXME: no iterator
        """
        for realm, id_, filename, ts, description, author in \
                self.env.db_query("""
                SELECT type, id, filename, time, description, author
                FROM attachment WHERE time > %s AND time < %s AND type = %s
                """, (to_utimestamp(start), to_utimestamp(stop), realm)):
            time = from_utimestamp(ts or 0)
            yield 'created', realm, id_, filename, time, description, author

    def get_timeline_events(self, req, resource_realm, start, stop):
        """Return an event generator suitable for ITimelineEventProvider.

        Events are changes to attachments on resources of the given
        `resource_realm.realm`.
        """
        for change, realm, id_, filename, time, descr, author in \
                self.get_history(start, stop, resource_realm.realm):
            attachment = resource_realm(id=id_).child(self.realm, filename)
            if 'ATTACHMENT_VIEW' in req.perm(attachment):
                yield 'attachment', time, author, (attachment, descr), self

    def render_timeline_event(self, context, field, event):
        attachment, descr = event[3]
        if field == 'url':
            return self.get_resource_url(attachment, context.href)
        elif field == 'title':
            name = get_resource_name(self.env, attachment.parent)
            title = get_resource_summary(self.env, attachment.parent)
            return tag_("%(attachment)s attached to %(resource)s",
                        attachment=tag.em(os.path.basename(attachment.id)),
                        resource=tag.em(name, title=title,
                                        class_='trac-parent-resource'))
        elif field == 'description':
            return format_to(self.env, None, context.child(attachment.parent),
                             descr)

    def get_search_results(self, req, resource_realm, terms, exclude=None):
        """Return a search result generator suitable for ISearchSource.

        Search results are attachments on resources of the given
        `resource_realm.realm` whose filename, description or author match
        the given terms.

        `exclude` is an optional `(sql, params)` tuple. The `sql` is a
        condition on the parent resource's `id` column that the
        attachment's parent must satisfy, e.g. `id NOT IN (...)`.
        """
        with self.env.db_query as db:
            sql_query, args = search_to_sql(
                    db, ['filename', 'description', 'author'], terms)
            query = """
                    SELECT id, time, filename, description, author
                    FROM attachment WHERE type = %s AND """ + sql_query
            args = (resource_realm.realm,) + args
            if exclude:
                query += ' AND ' + exclude[0]
                args += tuple(exclude[1])
            for id, time, filename, desc, author in db(query, args):
                attachment = resource_realm(id=id).child(self.realm, filename)
                if 'ATTACHMENT_VIEW' in req.perm(attachment):
                    yield (get_resource_url(self.env, attachment, req.href),
                           get_resource_shortname(self.env, attachment),
                           from_utimestamp(time), author,
                           shorten_result(desc, terms))

    # IResourceManager methods

    def get_resource_realms(self):
        yield self.realm

    def get_resource_url(self, resource, href, **kwargs):
        """Return an URL to the attachment itself.

        A `format` keyword argument equal to `'raw'` will be converted
        to the raw-attachment prefix.
        """
        if not resource.parent:
            return None
        format = kwargs.get('format')
        prefix = 'attachment'
        if format in ('raw', 'zip'):
            kwargs.pop('format')
            prefix = format + '-attachment'
        parent_href = unicode_unquote(get_resource_url(self.env,
                            resource.parent(version=None), Href('')))
        if not resource.id:
            # link to list of attachments, which must end with a trailing '/'
            # (see process_request)
            return href(prefix, parent_href, '', **kwargs)
        else:
            return href(prefix, parent_href, resource.id, **kwargs)

    def get_resource_description(self, resource, format=None, **kwargs):
        if not resource.parent:
            return _("Unparented attachment %(id)s", id=resource.id)
        if format == 'compact':
            return '%s (%s)' % (resource.id,
                    get_resource_name(self.env, resource.parent))
        elif format == 'summary':
            return Attachment(self.env, resource).description
        if resource.id:
            return _("Attachment '%(id)s' in %(parent)s", id=resource.id,
                     parent=get_resource_name(self.env, resource.parent))
        else:
            return _("Attachments of %(parent)s",
                     parent=get_resource_name(self.env, resource.parent))

    def resource_exists(self, resource):
        try:
            attachment = Attachment(self.env, resource)
            return os.path.exists(attachment.path)
        except ResourceNotFound:
            return False

    # Internal methods

    def _do_save_xhr(self, req, attachment):
        """Save an attachment posted by the drag-and-drop uploader and
        answer with JSON. Always terminates the request.
        """
        try:
            data = self._do_save(req, attachment, redirect=False)
        except PermissionError as e:
            self._send_json(req, 403, {'ok': False, 'message': str(e)})
        except TracError as e:
            self._send_json(req, 400, {'ok': False, 'message': str(e)})
        if data is not None:  # attachment validation failed
            self._send_json(req, 400, {
                'ok': False,
                'message': _("Invalid attachment %(filename)s",
                             filename=attachment.filename)})
        resource = attachment.resource
        self._send_json(req, 200, {'ok': True,
                                   'filename': attachment.filename,
                                   'href': self.get_resource_url(resource,
                                                                 req.href),
                                   'raw_href': self.get_resource_url(
                                       resource, req.href, format='raw')})

    def _send_json(self, req, status, data):
        req.send(json.dumps(data).encode('utf-8'), 'application/json',
                 status)

    def _do_save(self, req, attachment, redirect=True):
        req.perm(attachment.resource).require('ATTACHMENT_CREATE')
        parent_resource = attachment.resource.parent

        if 'cancel' in req.args:
            req.redirect(get_resource_url(self.env, parent_resource, req.href))

        upload = req.args.getfile('attachment')
        filename, fileobj, filesize = upload
        valid = self.prepare_upload(req, attachment, upload)
        if not valid:
            # Display the attach form with pre-existing data
            # NOTE: Local file path not known, file field cannot be repopulated
            add_warning(req, _("Note: File must be selected again."))
            data = self._render_form(req, attachment)
            data['is_replace'] = req.args.get('replace')
            return data

        old_attachment = None
        if req.args.get('replace'):
            try:
                old_attachment = Attachment(self.env,
                                            attachment.resource(id=filename))
            except ResourceNotFound:
                pass  # No existing attachment; add the file normally.
            else:
                # Confirm replacement permission for the existing file.
                req.perm(attachment.resource).require(
                    'ATTACHMENT_DELETE',
                    message=_("You don't have permission to replace the "
                              "attachment %(name)s. You can only replace "
                              "your own attachments. Replacing other's "
                              "attachments requires ATTACHMENT_DELETE "
                              "permission.", name=filename))
                if (not attachment.description.strip() and
                        old_attachment.description):
                    attachment.description = old_attachment.description
        if old_attachment is not None:
            attachment._replace(old_attachment, fileobj, filesize)
        else:
            attachment.insert(filename, fileobj, filesize)

        if not redirect:
            return None
        req.redirect(get_resource_url(self.env, attachment.resource(id=None),
                                      req.href))

    def prepare_upload(self, req, attachment, upload):
        """Validate a file and set its attachment metadata without saving it."""
        filename, fileobj, filesize = upload
        if not filename or fileobj is None:
            raise TracError(_("No file uploaded"))
        upload_failed = _("Upload failed for %(filename)s", filename=filename)
        if filesize == 0:
            raise TracError(_("Can't upload empty file"), upload_failed)
        if 0 <= self.max_size < filesize:
            raise TracError(_("Maximum attachment size: %(num)s",
                              num=pretty_size(self.max_size)), upload_failed)

        # Now the filename is known, update the attachment resource
        attachment.filename = filename
        attachment.description = req.args.get('description', '')
        attachment.author = get_reporter_id(req, 'author')

        # Validate attachment
        valid = True
        for manipulator in self.manipulators:
            for field, message in manipulator.validate_attachment(req,
                                                                  attachment):
                valid = False
                if field:
                    add_warning(req,
                        tag_("Attachment field %(field)s is invalid: "
                             "%(message)s", field=tag.strong(field),
                             message=message))
                else:
                    add_warning(req,
                        tag_("Invalid attachment: %(message)s",
                             message=message))
        return valid

    def _do_delete(self, req, attachment):
        req.perm(attachment.resource).require('ATTACHMENT_DELETE')

        parent_href = get_resource_url(self.env, attachment.resource.parent,
                                       req.href)
        if 'cancel' in req.args:
            req.redirect(parent_href)

        attachment.delete()
        req.redirect(parent_href)

    def _render_confirm_delete(self, req, attachment):
        req.perm(attachment.resource).require('ATTACHMENT_DELETE')
        return {'mode': 'delete',
                'title': _("%(attachment)s (delete)",
                           attachment=get_resource_name(self.env,
                                                        attachment.resource)),
                'attachment': attachment}

    def _render_form(self, req, attachment):
        req.perm(attachment.resource).require('ATTACHMENT_CREATE')
        # Also used to redisplay the form after a validation error
        add_stylesheet(req, 'common/css/ticket.css')
        add_script(req, 'common/js/attachment_image.js')
        add_script(req, 'common/js/attachment_form_dnd.js')
        return {'mode': 'new', 'author': get_reporter_id(req),
                'attachment': attachment, 'max_size': self.max_size}

    def _download_as_zip(self, req, parent, attachments=None, opened_file=None):
        if attachments is None:
            attachments = self.viewable_attachments(web_context(req, parent))
        max_size = self.max_zip_size

        def check_size(size):
            if size > max_size:
                raise TracError(_("Maximum total attachment size: %(num)s",
                                  num=pretty_size(max_size)),
                                _("Download failed"))

        check_size(sum(a.size for a in attachments))
        require_all = any(a._stored is not None for a in attachments)
        # A listed plain file may become compressed (or change size) before
        # it is opened. Do not start a successful response until the archive
        # of the actual open revisions is complete. ZIP bytes stay on disk.
        total_size = 0
        defect = None  # only tolerated in an archive of legacy files
        with TemporaryFile(prefix='trac-', suffix='.zip') as fileobj:
            with ZipFile(fileobj, 'w', ZIP_DEFLATED) as zipfile:
                for attachment in attachments:
                    if opened_file is not None:
                        source = nullcontext(opened_file)
                    else:
                        try:
                            attachment, source, _perm = self._open_for_view(
                                req, attachment)
                        except ResourceNotFound as e:
                            if require_all:
                                raise
                            defect = e
                            continue  # Legacy-only ZIP skips missing files.
                    with source as fd:
                        if attachment._stored is not None:
                            require_all = True
                            if defect is not None:
                                raise defect
                        actual_size = os.fstat(fd.fileno()).st_size
                        total_size += actual_size
                        check_size(total_size)
                        zipinfo = create_zipinfo(
                            attachment.filename, mtime=attachment.date,
                            comment=attachment.description)
                        zipinfo.file_size = actual_size
                        with zipfile.open(zipinfo, 'w') as entry:
                            if attachment._stored is None:
                                # A legacy record can have a wrong size,
                                # which doesn't affect a raw download either.
                                if actual_size != attachment.size:
                                    defect = TracError(_(
                                        "Attachment content size differs "
                                        "from its record"))
                                    if require_all:
                                        raise defect
                                # Bound the copy even if a file is modified
                                # in place after its initial size check.
                                copy_sized(fd, actual_size, entry)
                            else:
                                shutil.copyfileobj(fd, entry)
            req.send_response(200)
            req.send_header('Content-Type', 'application/zip')
            filename = 'attachments-%s-%s.zip' % \
                       (parent.realm, re.sub(r'[/\\:]', '-', str(parent.id)))
            req.send_header('Content-Disposition',
                            content_disposition('inline', filename))
            req.end_headers()
            fileobj.seek(0)
            while chunk := fileobj.read(64 * 1024):
                req.write(chunk)
        raise RequestDone

    def _render_list(self, req, parent):
        data = {
            'mode': 'list',
            'attachment': None,  # no specific attachment
            'attachments': self.attachment_data(web_context(req, parent))
        }

        return 'attachment.html', data

    def _open_for_view(self, req, attachment):
        """Return a revision, its open stream, and its permission context."""
        original = attachment
        original_record = attachment._stored
        # A legacy pathname is mutable even across two plain revisions. Pin
        # the descriptor and check it against the current row and pathname.
        # Retry a concurrent switch without taking a DB writer lock.
        for attempt in range(3):
            fd = attachment.open()
            try:
                revision = getattr(attachment, '_opened_replacement',
                                   attachment)
                if revision._stored is None:
                    current = Attachment(self.env, revision.resource)
                    if current._stored is None:
                        try:
                            matches = os.path.samestat(os.fstat(fd.fileno()),
                                                       os.stat(current.path))
                        except FileNotFoundError:
                            matches = False
                    else:
                        matches = False
                    if not matches:
                        fd.close()
                        attachment = current
                        continue
                    if current.date != revision.date:
                        revision = current

                perm = req.perm(revision.resource)
                if (original.date != revision.date or
                        original_record != revision._stored):
                    # The request's decision may reflect the previous author
                    # or metadata. Check the new revision independently.
                    perm.require('ATTACHMENT_VIEW')
                    perm = PermissionCache(self.env, req.authname,
                                           revision.resource)
                    perm.require('ATTACHMENT_VIEW')
                return revision, fd, perm
            except BaseException:
                fd.close()
                raise
        raise TracError(_("The attachment changed. Reload and try again."))

    def _render_view(self, req, attachment):
        perm = req.perm(attachment.resource)
        perm.require('ATTACHMENT_VIEW')
        format = req.args.get('format')
        encoding = req.args.get('encoding')

        def variant(permission):
            can_delete = 'ATTACHMENT_DELETE' in permission
            return (str(can_delete) if format in ('raw', 'txt', 'zip') else
                    [can_delete, encoding])

        # A cache hit need not decode any data. On a miss, only emit an ETag
        # after open(), since it can select a newer revision.
        if req.get_header('If-None-Match'):
            req.check_modified(attachment.date, variant(perm), early=True)

        previous = attachment
        attachment, stream, read_perm = self._open_for_view(req, attachment)
        with stream as fd:
            req.check_modified(attachment.date, variant(read_perm))
            data = {'mode': 'view',
                    'title': get_resource_name(self.env, attachment.resource),
                    'attachment': attachment}
            if format == 'zip':
                self._download_as_zip(req, attachment.resource.parent,
                                      [attachment], opened_file=fd)
            mimeview = Mimeview(self.env)

            # MIME type detection
            str_data = fd.read(1000)
            fd.seek(0)

            mime_type = mimeview.get_mimetype(attachment.filename, str_data)

            # Eventually send the file directly
            if format in ('raw', 'txt'):
                if not self.render_unsafe_content:
                    # Force browser to download files instead of rendering
                    # them, since they might contain malicious code enabling
                    # XSS attacks
                    req.send_header('Content-Disposition', 'attachment')
                if format == 'txt':
                    mime_type = 'text/plain'
                elif not mime_type:
                    mime_type = 'application/octet-stream'
                if 'charset=' not in mime_type:
                    charset = mimeview.get_charset(str_data, mime_type)
                    mime_type = mime_type + '; charset=' + charset
                if attachment._stored is not None:
                    attachment._send_verified(req, fd, mime_type)
                req.send_file(attachment.path, mime_type, source=fd,
                              allow_xsendfile=attachment is previous)

            # add ''Plain Text'' alternate link if needed
            if self.render_unsafe_content and \
                    mime_type and not mime_type.startswith('text/plain'):
                plaintext_href = get_resource_url(self.env,
                                                  attachment.resource,
                                                  req.href, format='txt')
                add_link(req, 'alternate', plaintext_href, _("Plain Text"),
                         mime_type, 'txt')

            # add ''Original Format'' alternate link (always)
            raw_href = get_resource_url(self.env, attachment.resource,
                                        req.href, format='raw')
            add_link(req, 'alternate', raw_href, _("Original Format"),
                     mime_type)

            self.log.debug("Rendering preview of file %s with mime-type %s",
                           attachment.filename, mime_type)

            data['preview'] = mimeview.preview_data(
                web_context(req, attachment.resource), fd,
                os.fstat(fd.fileno()).st_size, mime_type,
                attachment.filename, raw_href, annotations=['lineno'],
                encoding_query=('marks',))
            return data

    def _format_link(self, formatter, ns, target, label):
        link, params, fragment = formatter.split_link(target)
        ids = link.split(':', 2)
        attachment = None
        if link.startswith('./'):
            name = Attachment.decode_local_filename(link)
            if name is not None:
                attachment = formatter.resource.child(self.realm, name)
                if label == target.lstrip('/'):
                    label = name
        elif len(ids) == 3:
            known_realms = ResourceSystem(self.env).get_known_realms()
            # new-style attachment: TracLinks (filename:realm:id)
            if ids[1] in known_realms:
                attachment = Resource(ids[1], ids[2]).child(self.realm,
                                                            ids[0])
            else:  # try old-style attachment: TracLinks (realm:id:filename)
                if ids[0] in known_realms:
                    attachment = Resource(ids[0], ids[1]).child(self.realm,
                                                                ids[2])
        else:  # local attachment: TracLinks (filename)
            attachment = formatter.resource.child(self.realm, link)
        if attachment and 'ATTACHMENT_VIEW' in formatter.perm(attachment):
            try:
                Attachment(self.env, attachment)
            except ResourceNotFound:
                pass
            else:
                raw_href = get_resource_url(self.env, attachment,
                                            formatter.href, format='raw')
                title = get_resource_name(self.env, attachment)
                if ns.startswith('raw'):
                    return tag.a(label, class_='attachment',
                                 href=raw_href + params, title=title)
                href = get_resource_url(self.env, attachment, formatter.href)
                return tag(tag.a(label, class_='attachment', title=title,
                                 href=href + params),
                           tag.a('\u200b', class_='trac-rawlink',
                                 href=raw_href + params, title=_("Download")))
            # FIXME: should be either:
            #
            # model = Attachment(self.env, attachment)
            # if model.exists:
            #     ...
            #
            # or directly:
            #
            # if attachment.exists:
            #
            # (related to #4130)
        return tag.a(label, class_='missing attachment')


class _AttachmentFileChange:
    """Keep original bytes private until the outer DB transaction finishes."""

    def __init__(self, attachment, target=None):
        self.env = attachment.env
        self.key = (attachment.parent_realm, attachment.parent_id,
                    attachment.filename)
        self.stamp = to_utimestamp(attachment.date)
        self.source = attachment.path
        self.target = target
        self.destination = (attachment._get_path(self.env.attachments_dir,
                                                 *target) if target else None)
        self.installed = None

    @staticmethod
    def _install(source, destination):
        """Install without replacing any existing path, even on filesystems
        that do not support hard links.
        """
        try:
            os.link(source, destination)
        except FileExistsError:
            raise
        except OSError:
            _AttachmentFileChange._copy(source, destination)

    @staticmethod
    def _copy(source, destination):
        with open(source, 'rb') as src, open(destination, 'xb') as dst:
            try:
                shutil.copyfileobj(src, dst)
                dst.flush()
                os.fsync(dst.fileno())
                shutil.copystat(source, destination)
            except BaseException:
                created = os.fstat(dst.fileno())
                dst.close()
                try:
                    if os.path.samestat(created, os.lstat(destination)):
                        os.unlink(destination)
                except FileNotFoundError:
                    pass
                raise

    def stage(self, db):
        try:
            mode = os.lstat(self.source).st_mode
        except FileNotFoundError:
            return  # Removing a record with a missing file is supported.
        if not stat.S_ISREG(mode):
            raise TracError(_("Invalid attachment path"))
        # Sibling of the resource directory, which delete_all/reparent_all
        # may already have removed by the time the outer transaction ends.
        self.recovery = mkdtemp(prefix='.attachment-change-',
                                dir=os.path.dirname(os.path.dirname(
                                    self.source)))
        self.original = os.path.join(self.recovery, 'original')
        try:
            with open(os.path.join(self.recovery, 'metadata.json'), 'x',
                      encoding='utf-8') as manifest:
                json.dump(dict(source=self.key, target=self.target,
                               time=self.stamp), manifest, ensure_ascii=False)
                manifest.flush()
                os.fsync(manifest.fileno())
            os.rename(self.source, self.original)
        except BaseException:
            if not os.path.lexists(self.original):
                shutil.rmtree(self.recovery)
            raise
        db.on_completion(self.finish)
        if self.destination:
            # Do not expose a hard link to the only recovery copy: a later
            # in-place write to the destination must not change the original.
            self._copy(self.original, self.destination)
            self.installed = os.lstat(self.destination)

    def finish(self, outcome):
        try:
            if outcome == 'rollback':
                self._restore()
            elif outcome == 'check':
                # Observe and lock the pre-change row using a fresh DB
                # transaction. Never clobber a subsequent change or infer
                # the outcome from an exception type.
                with self.env.db_transaction as db:
                    where = ' WHERE type=%s AND id=%s AND filename=%s'
                    db('UPDATE attachment SET time=time' + where, self.key)
                    rows = db('SELECT COALESCE(time, 0) FROM attachment' +
                              where, self.key)
                    if ([t for t, in rows] != [self.stamp] or
                            self.target and db('SELECT 1 FROM attachment' +
                                               where, self.target)):
                        raise ValueError("Attachment transaction outcome "
                                         "not confirmed as rollback")
                    self._restore()
                    # Release the row lock without committing a no-op update
                    # (a SQLite reader may still hold its original lock).
                    db.rollback()
            elif outcome != 'committed':
                raise ValueError("Attachment transaction outcome unknown")
        except Exception:
            self.env.log.error("Attachment recovery data for %r retained at %s",
                               self.key, self.recovery, exc_info=True)
            if outcome == 'rollback':
                raise
            return

        # Once committed or restored, failure to remove the private backup
        # is a housekeeping warning, not an uncertain transaction outcome.
        try:
            shutil.rmtree(self.recovery)
        except OSError:
            self.env.log.warning("Could not clean up attachment recovery "
                                 "directory %s", self.recovery, exc_info=True)

    def _restore(self):
        os.makedirs(os.path.dirname(self.source), exist_ok=True)
        if self.installed is not None:
            try:
                current = os.lstat(self.destination)
                if (not os.path.samestat(self.installed, current) or
                        self.installed.st_size != current.st_size or
                        self.installed.st_mtime_ns != current.st_mtime_ns or
                        not filecmp.cmp(self.original, self.destination,
                                        shallow=False)):
                    raise ValueError("Destination file changed since staging")
            except (OSError, ValueError):
                # Keep the conflict, but restore the source if free. Do not
                # expose a hard link to the retained recovery original.
                self._copy(self.original, self.source)
                raise

        self._install(self.original, self.source)  # Never overwrite a file.
        if self.installed is not None:
            os.unlink(self.destination)


class _AttachmentNameUnavailable(TracError):
    """No reservation was made; the caller can still use its transaction."""


class _UncertainStorageReplacement(TracError):
    """A replacement must retain recovery data until explicitly reconciled."""


class Attachment(object):
    """Represents an attachment (new or existing)."""

    realm = AttachmentModule.realm

    @property
    def resource(self):
        return Resource(self.parent_realm, self.parent_id) \
               .child(self.realm, self.filename)

    def __init__(self, env, parent_realm_or_attachment_resource,
                 parent_id=None, filename=None):
        if isinstance(parent_realm_or_attachment_resource, Resource):
            resource = parent_realm_or_attachment_resource
            self.parent_realm = resource.parent.realm
            self.parent_id = str(resource.parent.id)
            self.filename = resource.id
        else:
            self.parent_realm = parent_realm_or_attachment_resource
            self.parent_id = str(parent_id)
            self.filename = filename

        self.env = env
        self._stored = None
        if self.filename:
            self._fetch(self.filename)
        else:
            self.filename = None
            self.description = None
            self.size = None
            self.date = None
            self.author = None

    def __repr__(self):
        return '<%s %r>' % (self.__class__.__name__, self.filename)

    def _from_database(self, filename, description, size, time, author,
                       generation=None, sha256=None, stored_size=None):
        self._stored = (Stored(generation, sha256, stored_size)
                        if generation is not None else None)
        self.filename = filename
        self.description = description
        self.size = int(size) if size else 0
        self.date = from_utimestamp(time or 0)
        self.author = author

    @staticmethod
    def _read_rows(env, parent_realm, parent_id, filename=None):
        # Plugins may inspect existing attachments while Trac is still
        # collecting upgrade participants. db47 has not run at that point.
        # Never recover from a missing table by assuming plaintext: on a
        # current database the storage table is required.
        version = env.database_version
        if version is not False and version < 47:
            # The public version property is cached until *all* upgrade
            # participants finish. A later participant can already be on
            # v47; consult the live version only on the old-schema path.
            version = DatabaseManager(env).get_database_version()
        if version is not False and version < 47:
            columns = tables = ''
        else:
            columns = ', s.generation, s.sha256, s.stored_size'
            tables = (' LEFT JOIN attachment_storage s ON a.type=s.type'
                      ' AND a.id=s.id AND a.filename=s.filename')
        sql = ('SELECT a.filename, a.description, a.size, a.time, a.author'
               + columns + ' FROM attachment a' + tables +
               ' WHERE a.type=%s AND a.id=%s')
        args = (parent_realm, str(parent_id))
        if filename is not None:
            sql += ' AND a.filename=%s'
            args += (filename,)
        return env.db_query(sql + ' ORDER BY a.time', args)

    def _fetch(self, filename):
        for row in self._read_rows(self.env, self.parent_realm,
                                   self.parent_id, filename):
            self._from_database(*row)
            break
        else:
            self.filename = filename
            raise ResourceNotFound(_("Attachment '%(title)s' does not exist.",
                                     title=self.title),
                                   _("Invalid Attachment"))

    # _get_path() and _get_hashed_filename() are class methods so that they
    # can be used in db28.py.

    @classmethod
    def _get_path(cls, attachments_dir, parent_realm, parent_id, filename):
        """Get the path of an attachment.

        WARNING: This method is used by db28.py for moving attachments from
        the old "attachments" directory to the "files" directory. Please check
        all changes so that they don't break the upgrade.
        """
        path = os.path.join(attachments_dir, parent_realm)
        hash = hashlib.sha1(parent_id.encode('utf-8')).hexdigest()
        path = os.path.join(path, hash[0:3], hash)
        if filename:
            path = os.path.join(path, cls._get_hashed_filename(filename))
        return os.path.normpath(path)

    _extension_re = re.compile(r'\.[A-Za-z0-9]+\Z')

    @classmethod
    def _get_hashed_filename(cls, filename):
        """Get the hashed filename corresponding to the given filename.

        WARNING: This method is used by db28.py for moving attachments from
        the old "attachments" directory to the "files" directory. Please check
        all changes so that they don't break the upgrade.
        """
        hash = hashlib.sha1(filename.encode('utf-8')).hexdigest()
        match = cls._extension_re.search(filename)
        return hash + match.group(0) if match else hash

    @property
    def legacy_path(self):
        return self._get_path(self.env.attachments_dir, self.parent_realm,
                              self.parent_id, self.filename)

    @property
    def path(self):
        """Physical storage path. Use open() for original attachment bytes."""
        return (self._stored.path(self.env) if self._stored is not None
                else self.legacy_path)

    @property
    def storage_key(self):
        return self.parent_realm, self.parent_id, self.filename

    def _storage_state(self):
        return [to_utimestamp(self.date), self.size,
                *(self._stored.values() if self._stored else (None,) * 3)]

    @property
    def title(self):
        return '%s:%s: %s' % (self.parent_realm, self.parent_id, self.filename)

    def _revision_condition(self):
        """Match the listed revision, including its physical representation.

        Offline conversion preserves the public timestamp. A client can
        retain this object across a conversion, so checking only the time
        could move or delete the wrong file. Check in the mutating statement
        itself, before changing either table or any file.
        """
        key = 'type=%s AND id=%s AND filename=%s'
        where = key + ' AND COALESCE(time, 0)=%s'
        args = (*self.storage_key, to_utimestamp(self.date), *self.storage_key)
        stored = 'SELECT 1 FROM attachment_storage WHERE ' + key
        if self._stored is None:
            return where + ' AND NOT EXISTS (' + stored + ')', args
        stored += ' AND generation=%s AND sha256=%s AND stored_size=%s'
        return (where + ' AND EXISTS (' + stored + ')',
                args + self._stored.values())

    def delete(self):
        """Delete the attachment, both the record in the database and
        the file itself.
        """
        assert self.filename, "Cannot delete non-existent attachment"

        with self.env.db_transaction as db:
            with closing(db.cursor()) as cursor:
                where, args = self._revision_condition()
                cursor.execute("DELETE FROM attachment WHERE " + where, args)
                if cursor.rowcount != 1:
                    raise TracError(_("The attachment changed. Reload and "
                                      "try again."))
            try:
                if self._stored is not None:
                    change = StorageTransition(self.env, self.storage_key,
                                               self._storage_state(), None,
                                               self.path, None)
                    db.on_completion(change.finish, after_rollback=True)
                    set_record(db, self.storage_key, None)
                else:
                    _AttachmentFileChange(self).stage(db)
            except Exception as e:
                db.require_rollback()
                if not isinstance(e, OSError):
                    raise
                self.env.log.error("Failed to stage attachment deletion %s",
                                   self.path, exc_info=True)
                raise TracError(_("Could not delete attachment")) from e

        self.env.log.info("Attachment removed: %s", self.title)

        for listener in AttachmentModule(self.env).change_listeners:
            listener.attachment_deleted(self)

    def move(self, new_realm=None, new_id=None, new_filename=None):
        """Move the attachment, changing one or more of its parent realm,
        parent id and filename.

        The new parent resource must exist.

        :since: 1.3.2
        """
        self._move(new_realm, new_id, new_filename, new_parent_must_exist=True)

    def insert(self, filename, fileobj, size, t=None, *, notify=True,
               exact_filename=False):
        """Create a new Attachment record and save the file content.
        """
        policy = AttachmentCompression(self.env).policy()
        self.size = int(size) if size else 0
        self.filename = None
        self._stored = None
        self._insert_change = None
        if t is None:
            t = datetime_now(utc)
        elif not isinstance(t, datetime):  # Compatibility with 0.11
            t = to_datetime(t, utc)
        self.date = t

        parent_resource = Resource(self.parent_realm, self.parent_id)
        if not resource_exists(self.env, parent_resource):
            raise ResourceNotFound(
                _("%(parent)s doesn't exist, can't create attachment",
                  parent=get_resource_name(self.env, parent_resource)))

        if not self._is_valid_path(self.path):
            raise TracError(_('Cannot create attachment "%(att)s" as '
                              '%(realm)s:%(id)s is invalid',
                              att=filename, realm=self.parent_realm,
                              id=self.parent_id))

        dir = self.path
        os.makedirs(dir, exist_ok=True)
        path = change = None
        registered = inserted = False
        transaction = self.env.db_transaction
        key = self.parent_realm, self.parent_id, filename
        try:
            with prepared_upload(self.env, dir, key, fileobj, self.size,
                                 policy) as (raw, candidate, staged, verified), \
                    transaction as db:
                # Acquire SQLite's writer before publishing any path which
                # hotcopy includes. No payload-sized operation precedes the
                # commit from here; an enclosing transaction keeps its own
                # atomicity (e.g. a new ticket with attachments).
                db("UPDATE attachment SET time=time WHERE 1=0")
                if not resource_exists(self.env, parent_resource):
                    raise ResourceNotFound(
                        _("%(parent)s doesn't exist, can't create attachment",
                          parent=get_resource_name(self.env, parent_resource)))
                try:
                    filename, targetfile = self._create_unique_file(
                        dir, filename, exact_filename=exact_filename, db=db,
                        candidate=candidate, policy=policy)
                    self.filename = filename
                    if targetfile is None:
                        # The unique DB key reserves this name. Do not put
                        # uncommitted plaintext at the public legacy path.
                        # A crash before the journal is durable must leave
                        # only private scratch (excluded from hotcopy).
                        target = candidate.path(self.env)
                        self._insert_path = None
                        change = StorageTransition(
                            self.env, self.storage_key, None,
                            [to_utimestamp(t), self.size, *candidate.values()],
                            None, target, inserted=True, verified_new=verified,
                            unpublished=staged)
                        db.on_completion(change.finish, after_rollback=True)
                        registered = True
                        self._insert_change = change
                        change.publish_generation(staged)
                        self._stored = candidate
                    else:
                        with targetfile:
                            path = self.legacy_path
                        os.replace(raw, path)  # our exclusive reservation
                        self._file_stat = os.lstat(path)
                        self._insert_path = path
                    # Also clear stale pointers when publishing plain bytes.
                    set_record(db, self.storage_key, self._stored)
                except _AttachmentNameUnavailable:
                    # All attempted reservations have already been undone.
                    raise
                except BaseException:
                    db.require_rollback()
                    raise
                self.env.log.info("New attachment: %s by %s", self.title,
                                  self.author)
                inserted = True
        except BaseException:
            # A failed commit is not proof of rollback. The record might have
            # been stored, and must then keep its file.
            if inserted:
                if not self.discard_uncommitted(self.env, transaction,
                                                [self]):
                    self.env.log.error("Could not confirm that the "
                                       "attachment %s was not stored. Its "
                                       "file is kept at %s", self.title,
                                       path, exc_info=True)
            elif change is not None:
                # Once registered, only the transaction finalizer knows
                # whether to clean up or retain the recovery evidence.
                if not registered:
                    change.finish('rollback')
            elif path is not None:
                try:
                    os.unlink(path)
                except OSError:
                    self.env.log.warning("Could not clean up failed attachment %s",
                                         path, exc_info=True)
            self.filename = None
            self._stored = None
            raise

        if notify:
            self.notify_added()

    def _replace(self, original, fileobj, size):
        """Replace an existing attachment from an upload request.

        Stage the upload on the same filesystem before touching the record.
        Updating the matching record first serializes the file switch with
        other DB-backed attachment changes. Retain the old file and metadata
        until the transaction has definitely committed. Do not blindly
        restore over a possibly committed or more recent update if the
        outcome of commit is unknown.
        """
        if self.resource != original.resource:
            raise TracError(_("The attachment changed while uploading. "
                              "Reload and try again."))
        path = self.legacy_path
        if not self._is_valid_path(path):
            raise TracError(_("Invalid attachment path"))

        policy = AttachmentCompression(self.env).policy()
        self.size = int(size)
        self.date = datetime_now(utc)
        if self.date == original.date:
            # The conditional update must also change the revision marker.
            self.date = from_utimestamp(to_utimestamp(original.date) + 1)

        directory = os.path.dirname(path)
        recovery = None
        keep_recovery = False

        def start_recovery(raw):
            # Called under the writer lock, after checking the revision.
            nonlocal recovery
            recovery = mkdtemp(prefix='.replace-', dir=directory)
            staged = os.path.join(recovery, 'new')
            os.rename(raw, staged)
            sync_dir(recovery)
            sync_dir(directory)
            return recovery, staged

        try:
            os.makedirs(directory, exist_ok=True)
            with prepared_upload(self.env, directory, self.storage_key, fileobj,
                                 self.size, policy) as upload:
                raw, candidate, frame, verified = upload
                if candidate is not None or original._stored is not None:
                    self._replace_storage(original, raw, candidate, frame,
                                          verified)
                else:
                    self._replace_plain(original, raw, start_recovery)
        except Exception as e:
            if isinstance(e, _UncertainStorageReplacement):
                keep_recovery = True
                raise TracError(_("Could not confirm replacement of the "
                                  "attachment. Contact the administrator "
                                  "before retrying.")) from e
            if isinstance(e, TracError):
                raise
            self.env.log.error("Could not replace attachment %s", self.title,
                               exc_info=True)
            raise TracError(_("Could not replace attachment")) from e
        finally:
            if recovery and not keep_recovery:
                try:
                    shutil.rmtree(recovery)
                except OSError:
                    self.env.log.warning("Could not clean up attachment "
                                         "replacement directory %s", recovery,
                                         exc_info=True)

        self._notify_replaced(original)

    def _replace_plain(self, original, raw, start_recovery):
        keep_recovery = False
        exchange_identity = None
        path = self.path
        try:
            transaction = self.env.db_transaction
            with transaction as db:
                # Only the outer transaction commits. Do not remove recovery
                # data while a calling plugin could still roll that back.
                if transaction.db is None:
                    raise TracError(_("Cannot replace attachment inside "
                                      "another database transaction."))
                with closing(db.cursor()) as cursor:
                    where, args = original._revision_condition()
                    cursor.execute("""
                        UPDATE attachment
                        SET description=%s, size=%s, time=%s, author=%s
                        WHERE """ + where, (self.description, self.size,
                                            to_utimestamp(self.date),
                                            self.author, *args))
                    if cursor.rowcount != 1:
                        raise TracError(_("The attachment changed while "
                                          "uploading. Reload and try again."))

                recovery, staged = start_recovery(raw)
                backup = os.path.join(recovery, 'original')
                # The stored file may already be missing on a damaged
                # environment. Allow repairing that record, but never follow
                # a link or try to replace a non-regular file.
                try:
                    old_info = os.lstat(path)
                    mode = old_info.st_mode
                except FileNotFoundError:
                    had_original = False
                else:
                    had_original = True
                    if not stat.S_ISREG(mode):
                        raise TracError(_("Invalid attachment path"))
                    preserve_access(path, staged, old_info, strict=False)
                    try:
                        os.link(path, backup)
                    except OSError:
                        # Some supported filesystems do not allow hard links.
                        with open(path, 'rb') as source, \
                                open(backup, 'xb') as saved:
                            shutil.copyfileobj(source, saved)
                            saved.flush()
                            shutil.copystat(path, backup)
                            try:
                                preserve_access(path, backup, old_info)
                            except AttachmentAccessError:
                                # Keep a byte backup for inspection, but
                                # never roll it back with different access.
                                # An atomic exchange also keeps the original
                                # inode (including its non-copyable owner).
                                exchange_identity = identity(old_info)
                            os.fsync(saved.fileno())

                # When commit fails or its outcome can't be established,
                # preserve enough information to restore the previous
                # version manually. Only explicitly named DB records are
                # downloadable; the recovery directory is not an attachment.
                with open(os.path.join(recovery, 'metadata.json'), 'x',
                          encoding='utf-8') as manifest:
                    json.dump(dict(realm=original.parent_realm,
                                   id=original.parent_id,
                                   filename=original.filename,
                                   description=original.description,
                                   size=original.size,
                                   time=to_utimestamp(original.date),
                                   author=original.author,
                                   had_original=had_original,
                                   exchange_original=exchange_identity,
                                   new_time=to_utimestamp(self.date)),
                              manifest, ensure_ascii=False)
                    manifest.flush()
                    os.fsync(manifest.fileno())

                # If the atomic switch itself fails on a local filesystem,
                # the original path is unchanged and the DB rolls back.
                keep_recovery = True
                if exchange_identity is not None:
                    # On success the original inode is at 'new'; 'original'
                    # always contains the old bytes, even before the swap.
                    backup = staged
                    try:
                        exchange_files(staged, path)
                    except OSError:
                        try:
                            active = stat_identity(path)
                            saved = stat_identity(staged)
                        except (OSError, TracError) as e:
                            raise _UncertainStorageReplacement(
                                'cannot inspect file exchange outcome') from e
                        if active == exchange_identity:
                            keep_recovery = False  # no switch took place
                        elif saved != exchange_identity:
                            # Never restore an unidentified inode.
                            raise _UncertainStorageReplacement(
                                'cannot establish file exchange outcome')
                        raise
                else:
                    try:
                        os.replace(staged, path)
                    except OSError:
                        # A failed local rename leaves the staged file in place.
                        if os.path.isfile(staged):
                            keep_recovery = False
                        raise
                # No later operations may run before the DB commits.
            keep_recovery = False
        except _UncertainStorageReplacement:
            raise
        except Exception as e:
            if keep_recovery and self._restore_uncommitted(
                    original, transaction, backup if had_original else None):
                keep_recovery = False
            if keep_recovery:
                self.env.log.error("Attachment replacement transaction has "
                                   "an uncertain outcome for %s. Recovery "
                                   "data retained at %s", self.title, recovery,
                                   exc_info=True)
                raise _UncertainStorageReplacement('uncertain replacement') from e
            if isinstance(e, TracError):
                raise
            self.env.log.error("Could not replace attachment %s", self.title,
                               exc_info=True)
            raise TracError(_("Could not replace attachment")) from e

    def _replace_storage(self, original, raw, candidate, frame, verified):
        """Switch a generation without overwriting the old representation."""
        new_path = candidate.path(self.env) if candidate else self.legacy_path
        staged = frame if candidate is not None else raw
        change = None
        before = original._storage_state()
        after = [to_utimestamp(self.date), self.size,
                 *(candidate.values() if candidate else (None,) * 3)]
        try:
            prepared = StorageTransition.prepare(
                self.env, before, after, original.path,
                staged, verified_new=verified)
            transaction = self.env.db_transaction
            with transaction as db:
                if transaction.db is None:
                    raise TracError(_("Cannot replace attachment inside "
                                      "another database transaction."))
                with closing(db.cursor()) as cursor:
                    where, args = original._revision_condition()
                    cursor.execute("""
                        UPDATE attachment
                        SET description=%s, size=%s, time=%s, author=%s
                        WHERE """ + where, (self.description, self.size,
                                            to_utimestamp(self.date),
                                            self.author, *args))
                    if cursor.rowcount != 1:
                        raise TracError(_("The attachment changed while uploading. "
                                          "Reload and try again."))
                if stat_identity(original.path) != prepared[0] or \
                        stat_identity(staged) != prepared[1]:
                    raise TracError(_("Attachment changed during replacement"))
                if prepared[0] is not None:
                    old_info = os.lstat(original.path)
                    with open(staged, 'r+b') as f:
                        preserve_access(original.path, staged, old_info,
                                        strict=False)
                        os.fsync(f.fileno())
                change = StorageTransition(
                    self.env, self.storage_key, before, after,
                    original.path, new_path, prepared=prepared,
                    unpublished=staged)
                db.on_completion(change.finish, after_rollback=True)
                if candidate is None:
                    change.publish_pending(source=staged)
                else:
                    change.publish_generation(staged)
                set_record(db, self.storage_key, candidate)
            self._stored = candidate
        except Exception as e:
            if change is not None and os.path.exists(change.journal):
                raise _UncertainStorageReplacement('uncertain replacement') from e
            if isinstance(e, TracError):
                raise
            raise TracError(_("Could not replace attachment")) from e

    def _notify_replaced(self, original):
        self.env.log.info("Attachment replaced: %s by %s",
                          self.title, self.author)
        # Preserve the two existing listener events, but emit only for a
        # committed replacement. A listener failure does not undo the upload
        # or report it as failed. Let the remaining listeners run.
        for listener in AttachmentModule(self.env).change_listeners:
            for notify, attachment in ((listener.attachment_deleted, original),
                                       (listener.attachment_added, self)):
                try:
                    notify(attachment)
                except Exception:
                    self.env.log.error("Attachment replacement listener "
                                       "failed for %s", self.title,
                                       exc_info=True)

    def _restore_uncommitted(self, original, transaction, backup):
        """Put the original file back if its replacement wasn't committed.

        A commit can fail without any doubt about its outcome, e.g. when
        another connection is reading a SQLite database. Return `False`,
        leaving the files alone, unless the database confirms that the
        original record is still the current one.
        """
        restored = False
        try:
            # The connection may be reused below. End the failed transaction
            # first, in order not to read its own uncommitted update.
            # Return the connection as the transaction would have done.
            self._end_failed_transaction(transaction)
            key = (self.parent_realm, self.parent_id, self.filename)
            with self.env.db_transaction as db:
                # Lock the record until the file has been restored.
                db("""UPDATE attachment SET time=time
                      WHERE type=%s AND id=%s AND filename=%s
                      """, key)
                rows = db("""SELECT COALESCE(time, 0) FROM attachment
                             WHERE type=%s AND id=%s AND filename=%s
                             """, key)
                if [time for time, in rows] == [to_utimestamp(original.date)]:
                    if backup is not None:
                        os.replace(backup, self.path)
                    elif os.path.lexists(self.path):
                        os.unlink(self.path)
                    restored = True
                # Nothing to commit, which could fail for the same reason.
                db.rollback()
        except Exception:
            self.env.log.error("Could not verify or restore attachment %s",
                               self.title, exc_info=True)
        return restored

    @staticmethod
    def _end_failed_transaction(transaction):
        """Roll back an outermost transaction whose commit failed, and return
        its connection."""
        if transaction.db.cnx is not None:
            try:
                transaction.db.rollback()
            finally:
                if not transaction.dbmgr._transaction_local.rdb:
                    transaction.db.close()

    @classmethod
    def discard_uncommitted(cls, env, transaction, attachments):
        """Remove the files of the new `attachments` only if the database
        confirms that none of them is stored after the commit of their
        `transaction` failed. Return whether that was confirmed.

        Finding no records isn't enough,
        since a commit whose response was lost might still be in progress on
        a database server. Inserting the same keys waits for it, and fails
        if it succeeded. The inserted records are always rolled back.

        The files are removed while the keys are reserved. Another request
        may nevertheless have stored and deleted the same names meanwhile,
        and a new upload creates its file before it needs the key. So a file
        is removed only if it is still the one written by `insert`.
        """
        if transaction.db is None:
            return False  # The outer transaction hasn't ended yet.
        try:
            cls._end_failed_transaction(transaction)
            with env.db_transaction as db:
                for attachment in attachments:
                    db("""INSERT INTO attachment (type, id, filename)
                          VALUES (%s,%s,%s)
                          """, (attachment.parent_realm, attachment.parent_id,
                                attachment.filename))
                for attachment in attachments:
                    attachment.discard_file()
                # Nothing to commit, which could fail for the same reason.
                db.rollback()
        except env.db_exc.IntegrityError:
            return False
        except Exception:
            env.log.error("Could not verify the failed creation of "
                          "attachments", exc_info=True)
            return False
        return True

    def discard_file(self):
        """Remove the file written by `insert`, unless it has been replaced
        by the file of a later attachment."""
        def identity(st):
            # The inode number alone can be reused by a later file.
            return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns

        path = getattr(self, '_insert_path', self.path)
        if path is None:
            # A compressed insertion published only the journalled frame.
            self._insert_change.discard_insertion()
            return
        try:
            if identity(os.lstat(path)) == identity(self._file_stat):
                os.unlink(path)
            else:
                self.env.log.warning("Not removing %s, which belongs to a "
                                     "later attachment", path)
        except FileNotFoundError:
            pass
        except OSError:
            self.env.log.warning("Could not clean up failed attachment %s",
                                 path, exc_info=True)
        change = getattr(self, '_insert_change', None)
        if change is not None:
            change.discard_insertion()

    def notify_added(self):
        """Notify attachment listeners once the attachment is committed."""
        for listener in AttachmentModule(self.env).change_listeners:
            listener.attachment_added(self)

    @classmethod
    def select(cls, env, parent_realm, parent_id):
        """Iterator yielding all `Attachment` instances attached to
        resource identified by `parent_realm` and `parent_id`.

        :return: a tuple containing the `filename`, `description`, `size`,
                 `time` and `author`.
        """
        for row in cls._read_rows(env, parent_realm, parent_id):
            attachment = Attachment(env, parent_realm, parent_id)
            attachment._from_database(*row)
            yield attachment

    @classmethod
    def delete_all(cls, env, parent_realm, parent_id):
        """Delete all attachments of a given resource.
        """
        attachment_dir = None
        with env.db_transaction as db:
            try:
                for attachment in cls.select(env, parent_realm, parent_id):
                    attachment_dir = os.path.dirname(attachment.legacy_path)
                    attachment.delete()
            except Exception:
                if attachment_dir is not None:
                    db.require_rollback()
                raise
        if attachment_dir and os.path.isdir(attachment_dir):
            try:
                os.rmdir(attachment_dir)
            except OSError as e:
                env.log.error("Can't delete attachment directory %s: %s",
                              attachment_dir,
                              exception_to_unicode(e, traceback=True))

    @classmethod
    def reparent_all(cls, env, parent_realm, parent_id, new_realm, new_id):
        """Reparent all attachments of a given resource to another resource.
        """
        attachment_dir = None
        with env.db_transaction as db:
            try:
                for attachment in list(cls.select(env, parent_realm, parent_id)):
                    attachment_dir = os.path.dirname(attachment.legacy_path)
                    attachment._move(new_realm, new_id)
            except Exception:
                if attachment_dir is not None:
                    db.require_rollback()
                raise
        if attachment_dir and os.path.isdir(attachment_dir):
            try:
                os.rmdir(attachment_dir)
            except OSError as e:
                env.log.error("Can't delete attachment directory %s: %s",
                              attachment_dir,
                              exception_to_unicode(e, traceback=True))

    def open(self):
        while True:
            path = self.path
            self.env.log.debug('Trying to open attachment at %s', path)
            try:
                if self._stored is not None:
                    return opened_payload(self.env, self._stored, self.size)
                return open(path, 'rb')
            except FileNotFoundError:
                pass
            # A replacement removes the previous representation, which this
            # object may still refer to, e.g. in a list of attachments.
            if not self._refresh_storage():
                raise ResourceNotFound(_("Attachment '%(filename)s' not found",
                                         filename=self.filename))

    def _refresh_storage(self):
        """Look up the current representation of the content, and return
        whether it has changed.

        Keep the revision marker (`date`), which prevents this object from
        changing or deleting an attachment replaced in the meantime.
        """
        try:
            current = Attachment(self.env, self.resource)
        except ResourceNotFound:
            return False
        if current._stored == self._stored:
            return False
        self._opened_replacement = current
        self._stored = current._stored
        self.size = current.size
        return True

    def _send_verified(self, req, stream, mimetype):
        """Serve verified original bytes without passing a compressed path
        to X-Sendfile. The context owning stream closes it on RequestDone.
        """
        last_modified = http_date(datetime.fromtimestamp(
            stream.attachment_mtime, localtz))
        if (req.get_header('If-None-Match') is None and
                last_modified == req.get_header('If-Modified-Since')):
            req.send_response(304)
            req.send_header('Content-Length', 0)
            req.end_headers()
            raise RequestDone

        def chunks(start, length):
            stream.seek(start)
            while length:
                data = stream.read(min(length, 128 * 1024))
                if not data:
                    raise TracError(_("Unexpected end of attachment"))
                length -= len(data)
                yield data

        # X-Sendfile frontends may have served ranges for plain attachments.
        # Serve the same logical byte ranges here, without giving the
        # frontend either the compressed or a transient decoded path.
        ranges = []
        range_header = req.get_header('Range')
        if_range = req.get_header('If-Range')
        if req.method == 'GET' and range_header and \
                (not if_range or if_range == last_modified):
            match = re.fullmatch(r'bytes=([0-9,-]+)', range_header)
            if match:
                specs = match.group(1).split(',')
                # Ignore pathological or malformed range sets.
                if len(specs) <= 16 and all(
                        re.fullmatch(r'[0-9]{0,19}-[0-9]{0,19}', r)
                        and r != '-' for r in specs):
                    for spec in specs:
                        start, end = spec.split('-')
                        if start:
                            start = int(start)
                            end = int(end) if end else self.size - 1
                            end = min(end, self.size - 1)
                        else:
                            start, end = max(0, self.size - int(end)), \
                                         self.size - 1
                        if 0 <= start <= end:
                            ranges.append((start, end))
                    if not ranges:
                        req.send_response(416)
                        req.send_header('Content-Range',
                                        'bytes */%d' % self.size)
                        req.send_header('Content-Length', 0)
                        req.end_headers()
                        raise RequestDone

        req.send_header('Last-Modified', last_modified)
        req.send_header('Accept-Ranges', 'bytes')

        if len(ranges) > 1:
            boundary = 'trac-' + hashlib.sha256(
                os.urandom(32)).hexdigest()
            parts = []
            for start, end in ranges:
                header = ('--%s\r\nContent-Type: %s\r\n'
                          'Content-Range: bytes %d-%d/%d\r\n\r\n'
                          % (boundary, mimetype, start, end, self.size))
                parts.append((start, end, header.encode('ascii')))
            trailer = ('--%s--\r\n' % boundary).encode('ascii')
            length = sum(len(h) + end - start + 3
                         for start, end, h in parts) + len(trailer)
            req.send_response(206)
            req.send_header('Content-Type',
                            'multipart/byteranges; boundary=' + boundary)
            req.send_header('Content-Length', length)
            req.end_headers()
            for start, end, header in parts:
                req.write(header)
                req.write(chunks(start, end-start+1))
                req.write(b'\r\n')
            req.write(trailer)
        else:
            req.send_response(206 if ranges else 200)
            start, end = ranges[0] if ranges else (0, self.size - 1)
            if ranges:
                req.send_header('Content-Range', 'bytes %d-%d/%d' %
                                (start, end, self.size))
            req.send_header('Content-Type', mimetype)
            req.send_header('Content-Length', end-start+1)
            req.end_headers()
            if req.method != 'HEAD':
                req.write(chunks(start, end-start+1))
        raise RequestDone

    def _move(self, new_realm=None, new_id=None, new_filename=None,
              new_parent_must_exist=False):
        """Move the attachment, changing one or more of its parent realm,
        parent id and filename.

        :since: 1.3.2
        """
        if not self.filename:
            raise TracError(_("Cannot rename non-existent attachment"))

        if new_realm is None:
            new_realm = self.parent_realm
        new_id = self.parent_id if new_id is None else str(new_id)
        if new_filename is None:
            new_filename = self.filename
        if (new_realm, new_id, new_filename) == \
                (self.parent_realm, self.parent_id, self.filename):
            raise TracError(_("Attachment not modified"))

        new_path = self._get_path(self.env.attachments_dir, new_realm, new_id,
                                  new_filename)
        new_title = '%s:%s: %s' % (new_realm, new_id, new_filename)

        if new_parent_must_exist:
            new_parent_resource = Resource(new_realm, new_id)
            if not resource_exists(self.env, new_parent_resource):
                raise ResourceNotFound(
                    _("%(target)s doesn't exist, can't move attachment",
                      target=get_resource_name(self.env, new_parent_resource)))
        elif new_realm not in ResourceSystem(self.env).get_known_realms():
            raise ResourceNotFound(
                _("%(target)s doesn't exist, can't move attachment",
                  target=new_realm))

        if not self._is_valid_path(new_path):
            raise TracError(_('Cannot move attachment "%(att)s" as "%(title)s" '
                              'is invalid', att=self.filename, title=new_title))

        # A compressed attachment has no file at the destination path.
        if storage_path_exists(new_path) or self.env.db_query("""
                SELECT 1 FROM attachment
                WHERE type=%s AND id=%s AND filename=%s
                """, (new_realm, new_id, new_filename)):
            raise TracError(_('Cannot move attachment "%(att)s" to "%(title)s" '
                              'as it already exists', att=self.filename,
                              title=new_title))

        with self.env.db_transaction as db:
            with closing(db.cursor()) as cursor:
                where, args = self._revision_condition()
                cursor.execute("""
                    UPDATE attachment SET type=%s, id=%s, filename=%s
                    WHERE """ + where, (new_realm, new_id, new_filename, *args))
                if cursor.rowcount != 1:
                    raise TracError(_("The attachment changed. Reload and "
                                      "try again."))
            try:
                # The destination was free, so this can only be stale.
                set_record(db, (new_realm, new_id, new_filename), None)
                if self._stored is not None:
                    db("""UPDATE attachment_storage
                          SET type=%s, id=%s, filename=%s
                          WHERE type=%s AND id=%s AND filename=%s
                          """, (new_realm, new_id, new_filename,
                                *self.storage_key))
                else:
                    os.makedirs(os.path.dirname(new_path), exist_ok=True)
                    _AttachmentFileChange(self, (new_realm, new_id,
                                                new_filename)).stage(db)
            except Exception as e:
                db.require_rollback()
                if not isinstance(e, OSError):
                    raise
                self.env.log.error("Failed to stage attachment move %s",
                                   self.path, exc_info=True)
                raise TracError(_('Could not move attachment "%(title)s"',
                                  title=self.title)) from e

        old_realm = self.parent_realm
        old_id = self.parent_id
        old_filename = self.filename
        self.parent_realm = new_realm
        self.parent_id = new_id
        self.filename = new_filename
        self.env.log.info("Attachment moved: %s", self.title)
        reparented = old_realm != new_realm or old_id != new_id

        for listener in AttachmentModule(self.env).change_listeners:
            if hasattr(listener, 'attachment_moved'):
                listener.attachment_moved(self, old_realm, old_id, old_filename)
            if reparented and hasattr(listener, 'attachment_reparented'):
                listener.attachment_reparented(self, old_realm, old_id)

    @staticmethod
    def decode_local_filename(spec):
        """Decode an escaped local attachment name, e.g. ./my%20file.png."""
        if not re.fullmatch(r'\./(?:[A-Za-z0-9_.~-]|%[0-9A-Fa-f]{2})+', spec):
            return None
        try:
            filename = unicode_unquote(spec[2:])
        except UnicodeError:
            return None
        if filename and '/' not in filename and \
                filename == normalize_filename(filename):
            return filename
        return None

    @staticmethod
    def filename_candidates(filename):
        """Yield the names tried for a new attachment, in order."""
        stem, ext = os.path.splitext(filename)
        yield filename
        for idx in range(2, 101):
            yield '%s.%d%s' % (stem, idx, ext)

    def _create_unique_file(self, dir, filename, *, exact_filename=False,
                            db, candidate, policy):
        """Claim a unique DB key; only plain storage needs a legacy file.

        The savepoint lets concurrent uploads retry another name, including
        on PostgreSQL where a failed INSERT aborts the current transaction.
        Do not release or commit the caller's transaction.
        """
        flags = os.O_CREAT + os.O_WRONLY + os.O_EXCL
        if hasattr(os, 'O_BINARY'):
            flags += os.O_BINARY
        candidates = ((filename,) if exact_filename else
                      self.filename_candidates(filename))
        sqlite = self.env.config.get('trac', 'database').startswith('sqlite:')
        # A calling plugin may already be using its own named savepoints.
        savepoint = None if sqlite else 'trac_attachment_name_' + uuid4().hex
        sql = "INSERT INTO attachment VALUES (%s,%s,%s,%s,%s,%s,%s)"
        for name in candidates:
            key = self.parent_realm, self.parent_id, name
            path = os.path.join(dir, self._get_hashed_filename(name))
            if storage_path_exists(path):
                continue
            values = (*key, self.size, to_utimestamp(self.date),
                      self.description, self.author)
            if sqlite:
                # insert() already acquired SQLite's sole writer. The key
                # cannot be taken between SELECT and INSERT. Avoid raising
                # a duplicate error: Trac's SQLite cursor would roll back
                # the entire connection, not just a savepoint.
                if db("SELECT 1 FROM attachment "
                      "WHERE type=%s AND id=%s AND filename=%s", key):
                    continue
                db(sql, values)
            else:
                db("SAVEPOINT " + savepoint)
                try:
                    db(sql, values)
                except self.env.db_exc.IntegrityError as e:
                    db("ROLLBACK TO SAVEPOINT " + savepoint)
                    db("RELEASE SAVEPOINT " + savepoint)
                    if (getattr(e, 'pgcode', None) == '23505'
                            or getattr(e, 'sqlstate', None) == '23505'
                            or e.args and e.args[0] == 1062):  # MySQL duplicate
                        continue
                    raise
                db("RELEASE SAVEPOINT " + savepoint)
            if candidate_fits(candidate, key, self.size, policy):
                return name, None
            try:
                return name, os.fdopen(os.open(path, flags, 0o666), 'wb')
            except FileExistsError:
                # A file not managed through this DB appeared since our
                # initial check. Leave it untouched and release our row.
                db("DELETE FROM attachment "
                   "WHERE type=%s AND id=%s AND filename=%s", key)
        raise _AttachmentNameUnavailable(
            _("Could not find a unique name for %(file)s.", file=filename))

    def _is_valid_path(self, path):
        """Return True if the path to the attachment is inside the
        environment attachments directory.
        """
        attachments_dir = self.env.attachments_dir
        return os.path.commonpath([attachments_dir, path]) == attachments_dir


class LegacyAttachmentPolicy(Component):
    """Default permission policy for the attachment system.

    Authenticated users can delete attachments they added.
    """
    implements(IPermissionPolicy)

    delegates = ExtensionPoint(ILegacyAttachmentPolicyDelegate)

    realm = AttachmentModule.realm

    # IPermissionPolicy methods

    _perm_maps = {
        'ATTACHMENT_CREATE': {'ticket': 'TICKET_APPEND', 'wiki': 'WIKI_MODIFY',
                              'milestone': 'MILESTONE_MODIFY'},
        'ATTACHMENT_VIEW': {'ticket': 'TICKET_VIEW', 'wiki': 'WIKI_VIEW',
                            'milestone': 'MILESTONE_VIEW'},
        'ATTACHMENT_DELETE': {'ticket': 'TICKET_ADMIN', 'wiki': 'WIKI_DELETE',
                              'milestone': 'MILESTONE_DELETE'},
    }

    def check_permission(self, action, username, resource, perm):
        perm_map = self._perm_maps.get(action)
        if not perm_map or not resource or resource.realm != self.realm:
            return

        # User can delete their own attachments.
        if resource.id and username != 'anonymous' and \
                action == 'ATTACHMENT_DELETE':
            attachment = Attachment(self.env, resource)
            if username == attachment.author:
                return True

        legacy_action = perm_map.get(resource.parent.realm)
        if legacy_action:
            decision = legacy_action in perm(resource.parent)
            if not decision:
                self.log.debug('LegacyAttachmentPolicy denied %s access to '
                               '%s. User needs %s',
                               username, resource, legacy_action)
            return decision
        else:
            for d in self.delegates:
                decision = d.check_attachment_permission(action, username,
                                                         resource, perm)
                if decision is not None:
                    return decision


class AttachmentAdmin(Component):
    """trac-admin command provider for attachment administration."""

    implements(IAdminCommandProvider)

    # IAdminCommandProvider methods

    def get_admin_commands(self):
        yield ('attachment list', '<realm:id>',
               """List attachments of a resource

               The resource is identified by its realm and identifier.""",
               self._complete_list, self._do_list)
        yield ('attachment add', '<realm:id> <path> [author] [description]',
               """Attach a file to a resource

               The resource is identified by its realm and identifier. The
               attachment will be named according to the base name of the
               file.
               """,
               self._complete_add, self._do_add)
        yield ('attachment remove', '<realm:id> <name>',
               """Remove an attachment from a resource

               The resource is identified by its realm and identifier.""",
               self._complete_remove, self._do_remove)
        yield ('attachment move',
               '<realm:id> <name> <new_realm:new_id> <new_name>',
               """Rename or move an attachment to another resource

               The resource is identified by its realm and identifier.
               """,
               self._complete_move, self._do_move)
        yield ('attachment export', '<realm:id> <name> [destination]',
               """Export an attachment from a resource to file or stdout

               The resource is identified by its realm and identifier. If no
               destination is specified, the attachment is output to stdout.
               """,
               self._complete_export, self._do_export)
        yield ('attachment compress', '--dry-run|--apply [--limit N]',
               """Compress existing attachments

               Stop all environment writers before --apply.
               Dry-run does not modify attachments.
               """, None, self._do_compress)
        yield ('attachment decompress', '--dry-run|--apply [--limit N]',
               """Convert compressed attachments to plain storage

               Stop all writers before --apply.
               """, None, self._do_decompress)
        yield ('attachment recover', '--dry-run|--apply',
               """Reconcile interrupted attachment storage switches

               Stop all environment writers before --apply.
               Unknown states are retained.
               """, None, self._do_recover)

    def _do_compress(self, *args):
        from trac.attachment_migration import convert
        convert(self.env, False, args)

    def _do_decompress(self, *args):
        from trac.attachment_migration import convert
        convert(self.env, True, args)

    def _do_recover(self, *args):
        from trac.attachment_migration import recover
        recover(self.env, args)

    def get_realm_list(self):
        rs = ResourceSystem(self.env)
        return PrefixList([each + ":" for each in rs.get_known_realms()
                                      if each != 'attachment'])

    def split_resource(self, resource):
        result = resource.split(':', 1)
        if len(result) != 2:
            raise AdminCommandError(_("Invalid resource identifier '%(id)s'",
                                      id=resource))
        return result

    def get_attachment_list(self, resource):
        realm, id_ = self.split_resource(resource)
        return [a.filename for a in Attachment.select(self.env, realm, id_)]

    def _complete_list(self, args):
        if len(args) == 1:
            return self.get_realm_list()

    def _complete_add(self, args):
        if len(args) == 1:
            return self.get_realm_list()
        elif len(args) == 2:
            return get_dir_list(args[1])

    def _complete_remove(self, args):
        if len(args) == 1:
            return self.get_realm_list()
        elif len(args) == 2:
            return self.get_attachment_list(args[0])

    def _complete_move(self, args):
        if len(args) in (1, 3):
            return self.get_realm_list()
        elif len(args) in (2, 4):
            return self.get_attachment_list(args[0])

    def _complete_export(self, args):
        if len(args) < 3:
            return self._complete_remove(args)
        elif len(args) == 3:
            return get_dir_list(args[2])

    def _do_list(self, resource):
        realm, id_ = self.split_resource(resource)
        print_table([(a.filename, pretty_size(a.size), a.author,
                      format_datetime(a.date, console_datetime_format),
                      a.description)
                     for a in Attachment.select(self.env, realm, id_)],
                    [_("Name"), _("Size"), _("Author"), _("Date"),
                     _("Description")])

    def _do_add(self, resource, path, author='trac', description=''):
        realm, id_ = self.split_resource(resource)
        attachment = Attachment(self.env, realm, id_)
        attachment.author = author
        attachment.description = description
        filename = normalize_filename(os.path.basename(path))
        with open(path, 'rb') as f:
            attachment.insert(filename, f, os.path.getsize(path))

    def _do_remove(self, resource, name):
        realm, id_ = self.split_resource(resource)
        attachment = Attachment(self.env, realm, id_, name)
        attachment.delete()

    def _do_move(self, old_resource, old_name, new_resource, new_name):
        old_realm, old_id = self.split_resource(old_resource)
        new_realm, new_id = self.split_resource(new_resource)
        attachment = Attachment(self.env, old_realm, old_id, old_name)
        attachment.move(new_realm, new_id, new_name)

    def _do_export(self, resource, name, destination=None):
        realm, id_ = self.split_resource(resource)
        attachment = Attachment(self.env, realm, id_, name)
        if destination is not None:
            if os.path.isdir(destination):
                destination = os.path.join(destination, name)
            if os.path.isfile(destination):
                raise AdminCommandError(_("File '%(name)s' exists",
                                          name=path_to_unicode(destination)))
        with attachment.open() as input:
            with file_or_std(destination, 'wb') as output:
                shutil.copyfileobj(input, output)
