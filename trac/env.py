# -*- coding: utf-8 -*-
#
# Copyright (C) 2003-2026 Edgewall Software
# Copyright (C) 2003-2007 Jonas Borgström <jonas@edgewall.com>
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

"""Trac Environment model and related APIs."""

from collections import deque
from contextlib import closing, contextmanager
import hashlib
import os.path
import re
import setuptools
import shutil
import sys
import time
from configparser import Error as ConfigParserError, RawConfigParser
from pathlib import Path
from subprocess import PIPE, Popen
from tempfile import mkdtemp
from urllib.parse import urlsplit

from trac import log
from trac.admin.api import (AdminCommandError, IAdminCommandProvider,
                            get_dir_list)
from trac.api import IEnvironmentSetupParticipant, ISystemInfoProvider
from trac.cache import CacheManager, cached
from trac.config import BoolOption, ChoiceOption, ConfigSection, \
                        Configuration, IntOption, Option, PathOption
from trac.core import Component, ComponentManager, ExtensionPoint, \
                      TracBaseError, TracError, implements
from trac.db.api import (DatabaseManager, QueryContextManager,
                         TransactionContextManager, parse_connection_uri)
from trac.db.convert import copy_tables
from trac.loader import load_components
from trac.util import as_bool, backup_config_file, copytree, create_file, \
                      get_pkginfo, is_path_below, lazy, makedirs
from trac.util.compat import close_fds
from trac.util.concurrency import threading
from trac.util.datefmt import pytz
from trac.util.text import exception_to_unicode, path_to_unicode, printerr, \
                           printferr, printfout, printout
from trac.util.translation import _
from trac.web.chrome import Chrome
from trac.web.href import Href

__all__ = ['Environment', 'IEnvironmentSetupParticipant', 'open_environment']


# Content of the VERSION file in the environment
_VERSION = 'Trac Environment Version 1'


class BackupError(TracBaseError, RuntimeError):
    """Exception raised during an upgrade when the DB backup fails."""


class Environment(Component, ComponentManager):
    """Trac environment manager.

    Trac stores project information in a Trac environment. It consists
    of a directory structure containing among other things:

    * a configuration file,
    * project-specific templates and plugins,
    * the wiki and ticket attachments files,
    * the SQLite database file (stores tickets, wiki pages...)
      in case the database backend is SQLite

    """

    implements(ISystemInfoProvider)

    required = True

    system_info_providers = ExtensionPoint(ISystemInfoProvider)
    setup_participants = ExtensionPoint(IEnvironmentSetupParticipant)
    _install_default_data = True

    components_section = ConfigSection('components',
        """Enable or disable components provided by Trac and plugins.
        The component to enable/disable is specified by the option name.
        The enabled state is determined by the option value: setting
        the value to `enabled` or `on` will enable the component, any
        other value (typically `disabled` or `off`) will disable the
        component.

        The option name is either the fully qualified name of the
        component or the module/package prefix of the component. The
        former enables/disables a specific component, while the latter
        enables/disables any component in the specified package/module.

        Consider the following configuration snippet:
        {{{#!ini
        [components]
        trac.ticket.report.ReportModule = disabled
        acct_mgr.* = enabled
        }}}

        The first option tells Trac to disable the
        [TracReports report module].
        The second option instructs Trac to enable all components in
        the `acct_mgr` package. The trailing wildcard is required for
        module/package matching.

        To view the list of active components, go to the ''Plugins''
        section of ''About Trac'' (requires `CONFIG_VIEW`
        [TracPermissions permission]).

        See also: TracPlugins
        """)

    shared_plugins_dir = PathOption('inherit', 'plugins_dir', '',
        """Path to the //shared plugins directory//.

        Plugins in that directory are loaded in addition to those in
        the directory of the environment `plugins`, with this one
        taking precedence.

        Non-absolute paths are relative to the Environment `conf`
        directory.
        """)

    base_url = Option('trac', 'base_url', '',
        """Base URL of the Trac site.

        This is used to produce documents outside of the web browsing
        context, such as URLs in notification e-mails that point to
        Trac resources.
        """)

    base_url_for_redirect = BoolOption('trac', 'use_base_url_for_redirect',
                                        False,
        """Optionally use `[trac] base_url` for redirects.

        In some configurations, usually involving running Trac behind
        a HTTP proxy, Trac can't automatically reconstruct the URL
        that is used to access it. You may need to use this option to
        force Trac to use the `base_url` setting also for
        redirects. This introduces the obvious limitation that this
        environment will only be usable when accessible from that URL,
        as redirects are frequently used.
        """)

    secure_cookies = BoolOption('trac', 'secure_cookies', False,
        """Restrict cookies to HTTPS connections.

        Trac sets the `secure` flag on its cookies on HTTPS requests.
        Enable this option to also set the flag when the web server
        reports HTTP to Trac, for example behind a TLS-terminating
        reverse proxy.
        """)

    anonymous_session_lifetime = IntOption(
        'trac', 'anonymous_session_lifetime', '90',
        """Lifetime of the anonymous session, in days.

        Set the option to 0 to disable purging old anonymous sessions.
        (''since 1.0.17'')""")

    project_name = Option('project', 'name', 'My Project',
        """Name of the project.""")

    project_description = Option('project', 'descr', 'My example project',
        """Short description of the project.""")

    project_url = Option('project', 'url', '',
        """URL of the project web site.

        This is usually the domain in which the `base_url` resides.
        For example, the project URL might be !https://myproject.com,
        with the Trac site (`base_url`) residing at either
        !https://trac.myproject.com or !https://myproject.com/trac.
        The project URL is added to the footer of notification e-mails.
        """)

    project_admin = Option('project', 'admin', '',
        """E-Mail address of the project's administrator.""")

    project_admin_trac_url = Option('project', 'admin_trac_url', '.',
        """Base URL of a Trac instance where errors in this Trac
        should be reported.

        This can be an absolute or relative URL, or '.' to reference
        this Trac instance. An empty value will disable the reporting
        buttons.
        """)

    project_footer = Option('project', 'footer',
                            '<a href="https://github.com/updateit-co-jp/'
                            'editroom-tracmoon" target="_blank"'
                            ' rel="noopener noreferrer" class="trac-github"'
                            ' aria-label="GitHub"></a>',
        """Page footer text (right-aligned).""")

    project_icon = Option('project', 'icon', 'common/tracmoon_favicon.svg',
        """URL of the icon of the project.""")

    log_type = ChoiceOption('logging', 'log_type',
                            log.LOG_TYPES + log.LOG_TYPE_ALIASES,
        """Logging facility to use.

        Should be one of (`none`, `file`, `stderr`, `syslog`, `winlog`).""",
        case_sensitive=False)

    log_file = Option('logging', 'log_file', 'trac.log',
        """If `log_type` is `file`, this should be a path to the
        log-file.  Relative paths are resolved relative to the `log`
        directory of the environment.""")

    log_level = ChoiceOption('logging', 'log_level',
                             log.LOG_LEVELS + log.LOG_LEVEL_ALIASES,
        """Level of verbosity in log.

        Should be one of (`CRITICAL`, `ERROR`, `WARNING`, `INFO`, `DEBUG`).
        """, case_sensitive=False)

    log_format = Option('logging', 'log_format', None,
        """Custom logging format.

        If nothing is set, the following will be used:

        `Trac[$(module)s] $(levelname)s: $(message)s`

        In addition to regular key names supported by the
        [http://docs.python.org/library/logging.html Python logger library]
        one could use:

        - `$(path)s`     the path for the current environment
        - `$(basename)s` the last path component of the current environment
        - `$(project)s`  the project name

        Note the usage of `$(...)s` instead of `%(...)s` as the latter form
        would be interpreted by the !ConfigParser itself.

        Example:
        `($(thread)d) Trac[$(basename)s:$(module)s] $(levelname)s: $(message)s`
        """)

    def __init__(self, path, create=False, options=[], default_data=True):
        """Initialize the Trac environment.

        :param path:   the absolute path to the Trac environment
        :param create: if `True`, the environment is created and otherwise,
                       the environment is expected to already exist.
        :param options: A list of `(section, name, value)` tuples that
                        define configuration options
        :param default_data: if `True` (the default), the environment is
                             populated with default data and Wiki pages
                             when created.
        """
        # zstd support is optional in CPython builds. Fail before creating
        # or modifying an environment when the required codec is unavailable.
        from trac.attachment_storage import require_zstd
        require_zstd()
        ComponentManager.__init__(self)

        self.path = os.path.normpath(os.path.normcase(path))
        self.log = None
        self.config = None

        if create:
            self.create(options, default_data)
            self._install_default_data = default_data
            try:
                for setup_participant in self.setup_participants:
                    setup_participant.environment_created()
            finally:
                del self._install_default_data
        else:
            self.verify()
            self.setup_config()

    def __repr__(self):
        return '<%s %r>' % (self.__class__.__name__, self.path)

    @lazy
    def name(self):
        """The environment name.

        :since: 1.2
        """
        return os.path.basename(self.path)

    @property
    def env(self):
        """Property returning the `Environment` object, which is often
        required for functions and methods that take a `Component` instance.
        """
        # The cached decorator requires the object have an `env` attribute.
        return self

    @property
    def system_info(self):
        """List of `(name, version)` tuples describing the name and
        version information of external packages used by Trac and plugins.
        """
        info = []
        for provider in self.system_info_providers:
            info.extend(provider.get_system_info() or [])
        return sorted(set(info),
                      key=lambda args: (args[0] != 'Trac', args[0].lower()))

    # ISystemInfoProvider methods

    def get_system_info(self):
        yield 'Trac', self.trac_version
        yield 'Python', sys.version
        yield 'setuptools', setuptools.__version__
        yield 'pytz', pytz.__version__
        if hasattr(self, 'webfrontend_version'):
            yield self.webfrontend, self.webfrontend_version

    def component_activated(self, component):
        """Initialize additional member variables for components.

        Every component activated through the `Environment` object
        gets three member variables: `env` (the environment object),
        `config` (the environment configuration) and `log` (a logger
        object)."""
        component.env = self
        component.config = self.config
        component.log = self.log

    def _component_name(self, name_or_class):
        name = name_or_class
        if not isinstance(name_or_class, str):
            name = name_or_class.__module__ + '.' + name_or_class.__name__
        return name.lower()

    @lazy
    def _component_rules(self):
        _rules = {}
        for name, value in self.components_section.options():
            name = name.rstrip('.*').lower()
            _rules[name] = as_bool(value)
        return _rules

    def is_component_enabled(self, cls):
        """Implemented to only allow activation of components that are
        not disabled in the configuration.

        This is called by the `ComponentManager` base class when a
        component is about to be activated. If this method returns
        `False`, the component does not get activated. If it returns
        `None`, the component only gets activated if it is located in
        the `plugins` directory of the environment.
        """
        component_name = self._component_name(cls)

        rules = self._component_rules
        cname = component_name
        while cname:
            enabled = rules.get(cname)
            if enabled is not None:
                return enabled
            idx = cname.rfind('.')
            if idx < 0:
                break
            cname = cname[:idx]

        # By default, all components in the trac package except
        # in trac.test or trac.tests are enabled
        return component_name.startswith('trac.') and \
               not component_name.startswith('trac.test.') and \
               not component_name.startswith('trac.tests.') or None

    def enable_component(self, cls):
        """Enable a component or module."""
        self._component_rules[self._component_name(cls)] = True
        super().enable_component(cls)

    @contextmanager
    def component_guard(self, component, reraise=False):
        """Traps any runtime exception raised when working with a component
        and logs the error.

        :param component: the component responsible for any error that
                          could happen inside the context
        :param reraise: if `True`, an error is logged but not suppressed.
                        By default, errors are suppressed.

        """
        try:
            yield
        except TracError as e:
            self.log.warning("Component %s failed with %s",
                             component, exception_to_unicode(e))
            if reraise:
                raise
        except Exception as e:
            self.log.error("Component %s failed with %s", component,
                           exception_to_unicode(e, traceback=True))
            if reraise:
                raise

    def verify(self):
        """Verify that the provided path points to a valid Trac environment
        directory."""
        try:
            with open(os.path.join(self.path, 'VERSION'),
                      encoding='utf-8') as f:
                tag = f.readline().rstrip()
        except Exception as e:
            raise TracError(_("No Trac environment found at %(path)s\n"
                              "%(e)s",
                              path=self.path, e=exception_to_unicode(e)))
        if tag != _VERSION:
            raise TracError(_("Unknown Trac environment type '%(type)s'",
                              type=tag))

    @lazy
    def db_exc(self):
        """Return an object (typically a module) containing all the
        backend-specific exception types as attributes, named
        according to the Python Database API
        (http://www.python.org/dev/peps/pep-0249/).

        To catch a database exception, use the following pattern::

            try:
                with env.db_transaction as db:
                    ...
            except env.db_exc.IntegrityError as e:
                ...
        """
        return DatabaseManager(self).get_exceptions()

    @property
    def db_query(self):
        """Return a context manager
        (`~trac.db.api.QueryContextManager`) which can be used to
        obtain a read-only database connection.

        Example::

            with env.db_query as db:
                cursor = db.cursor()
                cursor.execute("SELECT ...")
                for row in cursor.fetchall():
                    ...

        Note that a connection retrieved this way can be "called"
        directly in order to execute a query::

            with env.db_query as db:
                for row in db("SELECT ..."):
                    ...

        :warning: after a `with env.db_query as db` block, though the
          `db` variable is still defined, you shouldn't use it as it
          might have been closed when exiting the context, if this
          context was the outermost context (`db_query` or
          `db_transaction`).

        If you don't need to manipulate the connection itself, this
        can even be simplified to::

            for row in env.db_query("SELECT ..."):
                ...

        """
        return QueryContextManager(self)

    @property
    def db_transaction(self):
        """Return a context manager
        (`~trac.db.api.TransactionContextManager`) which can be used
        to obtain a writable database connection.

        Example::

            with env.db_transaction as db:
                cursor = db.cursor()
                cursor.execute("UPDATE ...")

        Upon successful exit of the context, the context manager will
        commit the transaction. In case of nested contexts, only the
        outermost context performs a commit. However, should an
        exception happen, any context manager will perform a rollback.
        You should *not* call `commit()` yourself within such block,
        as this will force a commit even if that transaction is part
        of a larger transaction.

        Like for its read-only counterpart, you can directly execute a
        DML query on the `db`::

            with env.db_transaction as db:
                db("UPDATE ...")

        :warning: after a `with env.db_transaction` as db` block,
          though the `db` variable is still available, you shouldn't
          use it as it might have been closed when exiting the
          context, if this context was the outermost context
          (`db_query` or `db_transaction`).

        If you don't need to manipulate the connection itself, this
        can also be simplified to::

            env.db_transaction("UPDATE ...")

        """
        return TransactionContextManager(self)

    def shutdown(self, tid=None):
        """Close the environment."""
        from trac.versioncontrol.api import RepositoryManager
        RepositoryManager(self).shutdown(tid)
        DatabaseManager(self).shutdown(tid)
        if tid is None:
            log.shutdown(self.log)

    def create(self, options=[], default_data=True):
        """Create the basic directory structure of the environment,
        initialize the database and populate the configuration file
        with default values.

        If options contains ('inherit', 'file'), default values will
        not be loaded; they are expected to be provided by that file
        or other options.

        :raises TracError: if the base directory of `path` does not exist.
        :raises TracError: if `path` exists and is not empty.
        """
        base_dir = os.path.dirname(self.path)
        if not os.path.exists(base_dir):
            raise TracError(_(
                "Base directory '%(env)s' does not exist. Please create it "
                "and retry.", env=base_dir))

        if os.path.exists(self.path) and os.listdir(self.path):
            raise TracError(_("Directory exists and is not empty."))

        # Create the directory structure
        if not os.path.exists(self.path):
            os.mkdir(self.path)
        os.mkdir(self.htdocs_dir)
        os.mkdir(self.log_dir)
        os.mkdir(self.plugins_dir)
        os.mkdir(self.templates_dir)

        # Create a few files
        create_file(os.path.join(self.path, 'VERSION'), _VERSION + '\n')
        create_file(os.path.join(self.path, 'README'),
                    'This directory contains a Trac environment.\n'
                    'Visit https://trac.edgewall.org/ for more information.\n')

        # Setup the default configuration
        os.mkdir(self.conf_dir)
        config = Configuration(self.config_file_path)
        for section, name, value in options:
            config.set(section, name, value)
        config.save()
        self.setup_config()
        if not any((section, option) == ('inherit', 'file')
                   for section, option, value in options):
            self.config.set_defaults(self)
            self.config.save()

        # Create the sample configuration
        create_file(self.config_file_path + '.sample')
        self._update_sample_config()

        # Create the database
        dbm = DatabaseManager(self)
        dbm.init_db()
        if default_data:
            dbm.insert_default_data()

    @lazy
    def database_version(self):
        """Returns the current version of the database.

        :since 1.0.2:
        """
        return DatabaseManager(self) \
               .get_database_version('database_version')

    @lazy
    def database_initial_version(self):
        """Returns the version of the database at the time of creation.

        In practice, for a database created before 0.11, this will
        return `False` which is "older" than any db version number.

        :since 1.0.2:
        """
        return DatabaseManager(self) \
               .get_database_version('initial_database_version')

    @lazy
    def trac_version(self):
        """Returns the version of Trac.
        :since: 1.2
        """
        from trac import core, __version__
        return get_pkginfo(core).get('version', __version__)

    def setup_config(self):
        """Load the configuration file."""
        self.config = Configuration(self.config_file_path,
                                    {'envname': self.name})
        if not self.config.exists:
            raise TracError(_("The configuration file is not found at "
                              "%(path)s", path=self.config_file_path))
        self.setup_log()
        plugins_dir = self.shared_plugins_dir
        load_components(self, plugins_dir and (plugins_dir,))

    @lazy
    def config_file_path(self):
        """Path of the trac.ini file."""
        return os.path.join(self.conf_dir, 'trac.ini')

    @lazy
    def log_file_path(self):
        """Path to the log file."""
        if not os.path.isabs(self.log_file):
            return os.path.join(self.log_dir, self.log_file)
        return self.log_file

    def _get_path_to_dir(self, *dirs):
        path = self.path
        for dir in dirs:
            path = os.path.join(path, dir)
        return os.path.normcase(os.path.realpath(path))

    @lazy
    def attachments_dir(self):
        """Absolute path to the attachments directory.

        :since: 1.3.1
        """
        return self._get_path_to_dir('files', 'attachments')

    @lazy
    def conf_dir(self):
        """Absolute path to the conf directory.

        :since: 1.0.11
        """
        return self._get_path_to_dir('conf')

    @lazy
    def files_dir(self):
        """Absolute path to the files directory.

        :since: 1.3.2
        """
        return self._get_path_to_dir('files')

    @lazy
    def htdocs_dir(self):
        """Absolute path to the htdocs directory.

        :since: 1.0.11
        """
        return self._get_path_to_dir('htdocs')

    @lazy
    def log_dir(self):
        """Absolute path to the log directory.

        :since: 1.0.11
        """
        return self._get_path_to_dir('log')

    @lazy
    def plugins_dir(self):
        """Absolute path to the plugins directory.

        :since: 1.0.11
        """
        return self._get_path_to_dir('plugins')

    @lazy
    def templates_dir(self):
        """Absolute path to the templates directory.

        :since: 1.0.11
        """
        return self._get_path_to_dir('templates')

    def setup_log(self):
        """Initialize the logging sub-system."""
        self.log, log_handler = \
            self.create_logger(self.log_type, self.log_file_path,
                               self.log_level, self.log_format)
        self.log.addHandler(log_handler)
        self.log.info('-' * 32 + ' environment startup [Trac %s] ' + '-' * 32,
                      self.trac_version)

    def create_logger(self, log_type, log_file, log_level, log_format):
        log_id = 'Trac.%s' % \
                 hashlib.sha1(self.path.encode('utf-8')).hexdigest()
        if log_format:
            log_format = log_format.replace('$(', '%(') \
                                   .replace('%(path)s', self.path) \
                                   .replace('%(basename)s', self.name) \
                                   .replace('%(project)s', self.project_name)
        return log.logger_handler_factory(log_type, log_file, log_level,
                                          log_id, format=log_format)

    def get_known_users(self, as_dict=False):
        """Returns information about all known users, i.e. users that
        have logged in to this Trac environment and possibly set their
        name and email.

        By default this function returns an iterator that yields one
        tuple for every user, of the form (username, name, email),
        ordered alpha-numerically by username. When `as_dict` is `True`
        the function returns a dictionary mapping username to a
        (name, email) tuple.

        :since 1.2: the `as_dict` parameter is available.
        """
        return self._known_users_dict if as_dict else iter(self._known_users)

    @cached
    def _known_users(self):
        # Use sorted() instead of "ORDER BY s.sid" in order to avoid filesort
        # caused by indexing only a prefix of column values on MySQL.
        users = self.db_query("""
                SELECT s.sid, n.value, e.value
                FROM session AS s
                 LEFT JOIN session_attribute AS n ON (n.sid=s.sid
                  AND n.authenticated=1 AND n.name = 'name')
                 LEFT JOIN session_attribute AS e ON (e.sid=s.sid
                  AND e.authenticated=1 AND e.name = 'email')
                WHERE s.authenticated=1
        """)
        return sorted(users, key=lambda u: u[0])

    @cached
    def _known_users_dict(self):
        return {u[0]: (u[1], u[2]) for u in self._known_users}

    def invalidate_known_users_cache(self):
        """Clear the known_users cache."""
        del self._known_users
        del self._known_users_dict

    def backup(self, dest=None):
        """Create a backup of the database.

        :param dest: Destination file; if not specified, the backup is
                     stored in a file called db_name.trac_version.bak
        """
        return DatabaseManager(self).backup(dest)

    def needs_upgrade(self):
        """Return whether the environment needs to be upgraded."""
        for participant in self.setup_participants:
            try:
                with self.component_guard(participant, reraise=True):
                    if participant.environment_needs_upgrade():
                        self.log.warning(
                            "Component %s requires an environment upgrade",
                            participant)
                        return True
            except Exception as e:
                raise TracError(_("Unable to check for upgrade of "
                                  "%(module)s.%(name)s: %(err)s",
                                  module=participant.__class__.__module__,
                                  name=participant.__class__.__name__,
                                  err=exception_to_unicode(e)))
        return False

    def upgrade(self, backup=False, backup_dest=None):
        """Upgrade database.

        :param backup: whether or not to backup before upgrading
        :param backup_dest: name of the backup file
        :return: whether the upgrade was performed
        """
        upgraders = []
        for participant in self.setup_participants:
            with self.component_guard(participant, reraise=True):
                if participant.environment_needs_upgrade():
                    upgraders.append(participant)
        if not upgraders:
            return

        if backup:
            try:
                self.backup(backup_dest)
            except Exception as e:
                raise BackupError(e) from e

        for participant in upgraders:
            self.log.info("upgrading %s...", participant)
            with self.component_guard(participant, reraise=True):
                participant.upgrade_environment()
            # Database schema may have changed, so close all connections
            dbm = DatabaseManager(self)
            if dbm.connection_uri != 'sqlite::memory:':
                dbm.shutdown()

        self._update_sample_config()
        del self.database_version
        return True

    @lazy
    def href(self):
        """The application root path"""
        return Href(urlsplit(self.abs_href.base).path)

    @lazy
    def abs_href(self):
        """The application URL"""
        if not self.base_url:
            self.log.warning("[trac] base_url option not set in "
                             "configuration, generated links may be incorrect")
        return Href(self.base_url)

    def _update_sample_config(self):
        filename = os.path.join(self.config_file_path + '.sample')
        if not os.path.isfile(filename):
            return
        config = Configuration(filename)
        config.set_defaults()
        try:
            config.save()
        except EnvironmentError as e:
            self.log.warning("Couldn't write sample configuration file (%s)%s",
                             e, exception_to_unicode(e, traceback=True))
        else:
            self.log.info("Wrote sample configuration file with the new "
                          "settings and their default values: %s",
                          filename)


env_cache = {}
env_cache_lock = threading.Lock()


def open_environment(env_path=None, use_cache=False):
    """Open an existing environment object, and verify that the database is up
    to date.

    :param env_path: absolute path to the environment directory; if
                     omitted, the value of the `TRAC_ENV` environment
                     variable is used
    :param use_cache: whether the environment should be cached for
                      subsequent invocations of this function
    :return: the `Environment` object
    """
    if not env_path:
        env_path = os.getenv('TRAC_ENV')
    if not env_path:
        raise TracError(_('Missing environment variable "TRAC_ENV". '
                          'Trac requires this variable to point to a valid '
                          'Trac environment.'))

    if use_cache:
        with env_cache_lock:
            env = env_cache.get(env_path)
            if env and env.config.parse_if_needed():
                # The environment configuration has changed, so shut it down
                # and remove it from the cache so that it gets reinitialized
                env.log.info('Reloading environment due to configuration '
                             'change')
                env.shutdown()
                del env_cache[env_path]
                env = None
            if env is None:
                env = env_cache.setdefault(env_path,
                                           open_environment(env_path))
            else:
                CacheManager(env).reset_metadata()
    else:
        env = Environment(env_path)
        try:
            needs_upgrade = env.needs_upgrade()
        except TracError as e:
            env.log.error("Exception caught while checking for upgrade: %s",
                          exception_to_unicode(e))
            raise
        except Exception as e:  # e.g. no database connection
            env.log.error("Exception caught while checking for upgrade: %s",
                          exception_to_unicode(e, traceback=True))
            raise
        else:
            if needs_upgrade:
                raise TracError(_('The Trac Environment needs to be upgraded. '
                                  'Run:\n\n  trac-admin "%(path)s" upgrade',
                                  path=env_path))

    return env


class EnvironmentAdmin(Component):
    """trac-admin command provider for environment administration."""

    implements(IAdminCommandProvider)

    # IAdminCommandProvider methods

    def get_admin_commands(self):
        yield ('convert_db', '<dburi> [new_env]',
               """Convert database

               Converts the database backend in the environment in which
               the command is run (in-place), or in a new copy of the
               environment. For an in-place conversion, the data is
               copied to the database specified in <dburi> and the
               [trac] database setting is changed to point to the new
               database. The new database must be empty, which for an
               SQLite database means the file should not exist. The data
               in the existing database is left unmodified.

               For a database conversion in a new copy of the environment,
               the environment in which the command is executed is copied
               and the [trac] database setting is changed in the new
               environment. The existing environment is left unmodified.

               Be sure to create a backup (see `hotcopy`) before converting
               the database, particularly when doing an in-place conversion.
               """,
               self._complete_convert_db, self._do_convert_db)
        yield ('deploy', '<directory>',
               'Extract static resources from Trac and all plugins',
               None, self._do_deploy)
        yield ('hotcopy', '<backupdir> [--no-database]',
               """Make a hot backup copy of an environment

               The database is backed up to the 'db' directory of the
               destination, unless the --no-database option is
               specified.
               """,
               None, self._do_hotcopy)
        yield ('sqlite stats', '',
               """Show SQLite page and file usage

               Reports reusable whole pages, not a prediction of space
               savings. WAL size is not the number of pending writes.
               """,
               None, self._do_sqlite_stats)
        yield ('sqlite vacuum', '--yes',
               """Rebuild the SQLite database to reclaim free space

               Stop Trac and other database users and verify a backup first.
               Allow twice the database size in extra free space and check
               temporary storage. VACUUM can change implicit rowids. Run
               sqlite stats to check the target before confirming.
               """,
               None, self._do_sqlite_vacuum)
        yield ('upgrade', '[--no-backup]',
               """Upgrade database to current version

               The database is backed up to the directory specified by [trac]
               backup_dir (the default is 'db'), unless the --no-backup
               option is specified. The shorthand alias -b can also be used
               to specify --no-backup.
               """,
               None, self._do_upgrade)

    def _do_sqlite_stats(self):
        self._sqlite_maintenance(vacuum=False)

    def _do_sqlite_vacuum(self, confirm=None):
        if confirm != '--yes':
            raise AdminCommandError(
                _("Stop database users, verify a backup and confirm with "
                  "--yes."), show_usage=True)
        self._sqlite_maintenance(vacuum=True)

    def _sqlite_maintenance(self, vacuum):
        from trac.db.sqlite_backend import (SQLiteConnection, SQLiteConnector,
                                            sqlite)

        dbm = DatabaseManager(self.env)
        if not dbm.connection_uri.startswith('sqlite:'):
            raise AdminCommandError(_("This command requires SQLite."))
        connector, args = dbm.get_connector()
        path = args['path']
        if not isinstance(connector, SQLiteConnector) or path == ':memory:':
            raise AdminCommandError(
                _("A file-backed SQLite database is required."))
        # VACUUM must not run in (or inadvertently commit) a caller's
        # transaction. Trac defers BEGIN until the first write.
        active = dbm._transaction_local
        if active.wdb or active.rdb:
            raise AdminCommandError(_("Database context already active."))

        try:
            with closing(dbm.get_connection()) as db:
                if not isinstance(db.cnx, SQLiteConnection) or \
                        db.in_transaction:
                    raise AdminCommandError(
                        _("Expected an idle SQLite connection."))
                with closing(db.cursor()) as cursor:
                    # An interactive session can still have a pooled
                    # connection to the old database after a config change.
                    cursor.execute('PRAGMA database_list')
                    main = next((name for _, schema, name in cursor
                                 if schema == 'main'), None)
                if not main or not os.path.samefile(main, path):
                    raise AdminCommandError(
                        _("Database path changed. Restart trac-admin."))
                size = self._print_sqlite_stats(db, main)
                if not vacuum:
                    return
                if shutil.disk_usage(os.path.dirname(main)).free < 2 * size:
                    raise AdminCommandError(
                        _("VACUUM requires a safety margin of %(size)d "
                          "free bytes on the database volume.",
                          size=2 * size))
                db('VACUUM')
                printout(_("VACUUM completed."))
                self._print_sqlite_stats(db, main)
        except (sqlite.Error, OSError) as e:
            raise AdminCommandError(_("SQLite: %(error)s", error=e)) from e

    @staticmethod
    def _print_sqlite_stats(db, path):
        # Read related counters from a single snapshot; release it before
        # checking filesystem sizes or running VACUUM.
        stats = {}
        with closing(db.cursor()) as cursor:
            cursor.execute('BEGIN')
            try:
                for key in ('journal_mode', 'auto_vacuum', 'page_size',
                            'page_count', 'freelist_count'):
                    cursor.execute('PRAGMA main.' + key)
                    stats[key] = cursor.fetchone()[0]
            finally:
                # PyFormatCursor already rolls back on database errors.
                if db.in_transaction:
                    cursor.execute('ROLLBACK')
        stats['logical_bytes'] = stats['page_size'] * stats['page_count']
        stats['freelist_bytes'] = stats['page_size'] * stats['freelist_count']
        stats['database_bytes'] = os.path.getsize(path)
        try:
            stats['wal_bytes'] = os.path.getsize(path + '-wal')
        except FileNotFoundError:
            stats['wal_bytes'] = 0
        printout('database=' + path)
        for key, value in stats.items():
            printout('%s=%s' % (key, value))
        return stats['logical_bytes']

    def _do_convert_db(self, dburi, env_path=None):
        if env_path:
            return self._do_convert_db_in_new_env(dburi, env_path)
        else:
            return self._do_convert_db_in_place(dburi)

    def _complete_convert_db(self, args):
        if len(args) == 2:
            return get_dir_list(args[1])

    def _do_deploy(self, dest):
        target = os.path.normpath(dest)
        chrome_target = os.path.join(target, 'htdocs')
        script_target = os.path.join(target, 'cgi-bin')
        chrome = Chrome(self.env)

        # Check source and destination to avoid recursively copying files
        for provider in chrome.template_providers:
            paths = list(provider.get_htdocs_dirs() or [])
            if not paths:
                continue
            for key, root in paths:
                if not root:
                    continue
                source = os.path.normpath(root)
                dest = os.path.join(chrome_target, key)
                if os.path.exists(source) and is_path_below(dest, source):
                    raise AdminCommandError(
                        _("Resources cannot be deployed to a target "
                          "directory that is equal to or below the source "
                          "directory '%(source)s'.\n\nPlease choose a "
                          "different target directory and try again.",
                          source=source))

        # Copy static content
        makedirs(target, overwrite=True)
        makedirs(chrome_target, overwrite=True)
        printout(_("Copying resources from:"))
        for provider in chrome.template_providers:
            paths = list(provider.get_htdocs_dirs() or [])
            if not paths:
                continue
            printout('  %s.%s' % (provider.__module__,
                                  provider.__class__.__name__))
            for key, root in paths:
                if not root:
                    continue
                source = os.path.normpath(root)
                printout('   ', source)
                if os.path.exists(source):
                    dest = os.path.join(chrome_target, key)
                    copytree(source, dest, overwrite=True)

        # Create and copy scripts
        makedirs(script_target, overwrite=True)
        printout(_("Creating scripts."))
        data = {'env': self.env, 'executable': sys.executable, 'repr': repr}
        for script in ('cgi', 'fcgi', 'wsgi'):
            dest = os.path.join(script_target, 'trac.' + script)
            template = chrome.load_template('deploy_trac.' + script, text=True)
            text = chrome.render_template_string(template, data, text=True)

            fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o777)
            try:
                out = os.fdopen(fd, 'w', encoding='utf-8')
            except:
                os.close(fd)
                raise
            with out:
                out.write(text)

    def _sqlite_hotcopy_paths(self, no_db):
        # Resolve connection options exactly as the SQLite connector does.
        db_path = DatabaseManager(self.env).get_connector()[1]['path']
        if db_path == ':memory:':
            if no_db:
                return [], None
            raise AdminCommandError(_(
                "A file-backed SQLite database is required."))

        # Omit both the configured name and the actual file from the tree.
        # The live main file alone may miss committed changes in the WAL.
        root = os.path.realpath(self.env.path)
        resolved = os.path.realpath(db_path)
        # Even an external DB may appear in the tree under a junction. Its
        # real basename can differ from the configured file symlink.
        paths = {os.path.normpath(db_path), resolved}
        relative = None
        if is_path_below(resolved, root):
            relative = os.path.relpath(resolved, root)
            paths.add(os.path.join(self.env.path, relative))
        suffixes = ('', '-journal', '-stmtjrnl', '-shm', '-wal')
        skip = [path + suffix for path in paths for suffix in suffixes]
        if no_db:
            return skip, None

        # copytree preserves symlinks. Never write the snapshot through a
        # copied link or through a relative path outside of the backup.
        if relative is not None and is_path_below(db_path, self.env.path):
            configured = os.path.relpath(db_path, self.env.path)
            if configured == relative:
                return skip, relative
            if os.path.normcase(configured) == os.path.normcase(relative):
                # Windows realpath returns the spelling on disk. Accept an
                # ordinary path, but not a link to a case-only variant in a
                # directory with case sensitivity enabled.
                entry = Path(self.env.path)
                for part in Path(configured).parts:
                    entry /= part
                    if entry.is_symlink() or entry.is_junction():
                        break
                else:
                    return skip, relative
        raise AdminCommandError(_(
            "Hotcopy requires a regular SQLite database inside the "
            "environment. Back up the database separately and use "
            "--no-database."))

    @staticmethod
    def _hotcopy_unresolved_links(env_path):
        """List the links in the attachment tree of a copied environment
        which don't lead to data *within that copy*.

        copytree preserves links, not their referents. In particular an
        absolute link to the live environment is not independent of it.
        """
        root = Path(env_path).resolve()
        unresolved = []

        def resolve_link(path):
            """Return the target, or `None` if it isn't in the copy."""
            parts = deque((path.name,))
            parent = path.parent
            hops = 0
            while parts:
                part = parts.popleft()
                if part == '..':
                    if parent == root:
                        return None
                    parent = parent.parent
                    continue
                target = parent / part
                if target.is_junction():
                    return None  # Junctions name an absolute target.
                if target.is_symlink():
                    hops += 1
                    link = target.readlink()
                    if link.anchor or hops > 40:
                        return None
                    # Keep ".." in order: a previous component can be a link.
                    parts.extendleft(reversed(link.parts))
                else:
                    parent = target
            # A missing component followed by '..' must not turn a
            # dangling link into an apparently valid target.
            return parent if path.exists() else None

        directory = root
        for name in ('files', 'attachments'):
            path = directory / name
            if path.is_symlink() or path.is_junction():
                directory = resolve_link(path)
                if directory is None:
                    return [path]
            elif path.exists():
                directory = path
            else:
                return []  # No attachments directory in a fresh environment.
        todo = [directory]
        seen = set()
        while todo:
            directory = todo.pop()
            if directory in seen:
                continue
            seen.add(directory)
            with os.scandir(directory) as entries:
                for entry in entries:
                    path = Path(entry.path)
                    if entry.is_symlink() or entry.is_junction():
                        target = resolve_link(path)
                        if target is None or target == directory or \
                                target in directory.parents:
                            unresolved.append(path)
                        elif target.is_dir():
                            todo.append(target)
                    elif entry.is_dir(follow_symlinks=False):
                        todo.append(path)
        return sorted(unresolved)

    def _do_hotcopy(self, dest, no_db=None):
        if no_db not in (None, '--no-database'):
            raise AdminCommandError(_("Invalid argument '%(arg)s'", arg=no_db),
                                    show_usage=True)

        if os.path.exists(dest):
            raise TracError(_("hotcopy can't overwrite existing '%(dest)s'",
                              dest=path_to_unicode(dest)))

        # A destination under an existing child directory would be visited
        # by copytree as part of the source, while holding the DB writer lock.
        # Resolve links before starting the transaction or creating files.
        # Directories which are yet to be created in the environment itself
        # are safe: copytree lists the environment before creating them.
        root = os.path.realpath(self.env.path)
        parent = os.path.dirname(os.path.realpath(dest))
        top = None
        nested_error = _("The hotcopy destination must be outside the "
                         "source environment.")
        if is_path_below(parent, root):
            top = os.path.relpath(parent, root).split(os.sep)[0]
            if top == os.curdir:
                top = None  # Direct child of the environment.
            elif os.path.lexists(os.path.join(root, top)):
                raise AdminCommandError(nested_error)

        printout(_("Hotcopying %(src)s to %(dst)s ...",
                   src=path_to_unicode(self.env.path),
                   dst=path_to_unicode(dest)))
        connection_uri = DatabaseManager(self.env).connection_uri
        prefix = connection_uri.split(':', 1)[0]
        skip = []
        sqlite_path = None
        if prefix == 'sqlite':
            skip, sqlite_path = self._sqlite_hotcopy_paths(no_db)

        # Matching private scratch is never referenced by a committed row
        # or a recovery journal. It may appear or disappear while we copy.
        from trac.attachment_storage import READ_PREFIX, UPLOAD_PREFIX, \
                                            pending_journals
        attachroot = os.fsencode(self.env.attachments_dir)
        upload_prefix = os.fsencode(UPLOAD_PREFIX)
        read_prefix = os.fsencode(READ_PREFIX)

        # Recognise both earlier formats too: after an interrupted upload,
        # its private scratch may outlive the process which created it.
        raw_upload = re.compile(
            re.escape(upload_prefix) + rb'(?:'
            rb'([0-9a-f]{12})[0-9a-f]{15}|'
            rb'([0-9a-f]{20})[0-9a-f]{12}|'
            rb'[0-9a-f]{32}-([0-9a-f]{40}))')
        unknown_uploads = []

        def skip_upload(path):
            name = os.path.basename(path)
            if not name.startswith(upload_prefix):
                return False
            # The environment itself can be opened through a symbolic link.
            parent = os.path.normcase(os.path.realpath(os.path.dirname(path)))
            if is_path_below(parent, attachroot):
                parts = os.path.relpath(parent, attachroot).split(
                    os.fsencode(os.sep))
                if (parts == [b'.zstd-storage'] or len(parts) == 3 and
                        len(parts[2]) == 40 and parts[1] == parts[2][:3]):
                    return True
            # A realm, hash bucket, or resource directory may itself be a
            # link. Identify the real resource directory, not just the
            # basename: unrelated files elsewhere must remain in the copy.
            # Only inspect one hash bucket per realm, not all resources or
            # attachment rows; the first upload for a resource has no
            # committed row yet.
            m = raw_upload.fullmatch(name)
            if m:
                resource = m[m.lastindex]  # Its resource hash prefix.
                try:
                    for realm in os.listdir(attachroot):
                        bucket = os.path.join(attachroot, realm, resource[:3])
                        try:
                            entries = os.listdir(bucket)
                        except (FileNotFoundError, NotADirectoryError):
                            continue
                        for entry in entries:
                            if entry.startswith(resource) and \
                                    os.path.normcase(os.path.realpath(
                                        os.path.join(bucket, entry))) == parent:
                                return True
                except FileNotFoundError:
                    return False
                except OSError:
                    unknown_uploads.append(os.fsdecode(path))
                    return True
            return False

        def inspect_journals():
            # A store reached through a symbolic link which leaves the
            # environment is not part of this snapshot. Do not list its
            # recovery directory; the rest can still be saved. The files
            # below a directory junction are copied, so do inspect those.
            root = os.path.realpath(self.env.path)
            source = self.env.path
            for part in ('files', 'attachments'):
                source = os.path.join(source, part)
                if os.path.islink(source) and \
                        not is_path_below(os.path.realpath(source), root):
                    return set(), _("attachment files are outside the "
                                    "environment")
            try:
                return set(pending_journals(self.env)), None
            except (OSError, TracError) as e:
                # An unreadable or unsupported attachment store is not a
                # reason to lose the database backup too. Never call the
                # resulting copy complete, even if its links are portable.
                return set(), e

        # Unlike symbolic links, directory junctions look like directories
        # to copytree, which copies the files of their targets. That makes
        # the copy independent, also of another volume. Only omit those
        # which lead back to a directory being copied, or to the copy.
        skipped_junctions = []

        destination = os.path.realpath(os.fsencode(dest))

        def is_cyclic(path):
            target = os.path.realpath(path)
            if (is_path_below(destination, target) or
                    is_path_below(target, destination)):
                return True
            root = os.path.normpath(os.fsencode(self.env.path))
            parent = os.path.normpath(path)
            while parent != root:
                parent = os.path.dirname(parent)
                if is_path_below(os.path.realpath(parent), target):
                    return True
            return False

        # The lexical skip list handles the normal tree, but copying the
        # contents of a junction can reach the same live SQLite directory
        # under another name. Compare canonical parents only for matching
        # basenames, leaving ordinary attachment traversal inexpensive.
        def canonical_entry(path):
            parent, name = os.path.split(path)
            return os.path.normcase(os.path.join(os.path.realpath(parent), name))

        sqlite_skip = {canonical_entry(os.fsencode(p)) for p in skip}
        sqlite_names = {os.path.basename(p) for p in sqlite_skip}

        def is_read_scratch(path):
            # The decompressed content of an attachment being viewed. Readers
            # are not blocked by the database lock.
            parent, name = os.path.split(path)
            return name.startswith(read_prefix) and \
                os.path.normcase(os.path.realpath(parent)) == \
                os.path.join(attachroot, b'.zstd-storage')

        def skip_entry(path):
            if os.path.isjunction(path) and is_cyclic(path):
                skipped_junctions.append(os.fsdecode(path))
                return True
            name = os.path.normcase(os.path.basename(path))
            if name in sqlite_names and canonical_entry(path) in sqlite_skip:
                return True
            return is_read_scratch(path) or skip_upload(path)

        @contextmanager
        def lock_for_copy():
            deadline = time.monotonic() + 5
            while True:
                with self.env.db_transaction as db:
                    db("UPDATE " + db.quote('system') +
                       " SET name=NULL WHERE name IS NULL")
                    pending, error = inspect_journals()
                    if not pending or time.monotonic() >= deadline:
                        if pending:
                            printerr(_("Attachment recovery is pending. It is "
                                       "included in the copy; run attachment "
                                       "recover --dry-run to inspect it."))
                        yield error
                        return
                # Wait *without* SQLite's writer lock. Then re-acquire the
                # lock and recheck, including any intervening new journals.
                while pending and time.monotonic() < deadline:
                    time.sleep(0.05)
                    current, _error = inspect_journals()
                    pending.intersection_update(current)

        with lock_for_copy() as journal_error:
            if journal_error is not None:
                printerr(_("Attachment recovery records could not be "
                           "checked in %(path)s: %(error)s. This backup "
                           "is incomplete.", path=self.env.attachments_dir,
                           error=str(journal_error)))
            # A competing backup can create the previously absent parent
            # while we wait for the DB lock. Validate the very listing
            # that copytree will traverse, before it creates the destination.
            entries = None
            if top is not None:
                entries = os.listdir(os.fsencode(self.env.path))
                if (os.fsencode(os.path.normcase(top)) in
                        map(os.path.normcase, entries) or
                        os.path.lexists(os.path.join(root, top))):
                    raise AdminCommandError(nested_error)
            try:
                copytree(self.env.path, dest, symlinks=1, skip=skip,
                         skip_if=skip_entry, root_entries=entries)
            except shutil.Error as e:
                retval = 1
                printerr(_("The following errors happened while copying "
                           "the environment:"))
                for src, dst, err in e.args[0]:
                    src = path_to_unicode(src)
                    if src in err:
                        printerr('  %s' % err)
                    else:
                        printerr("  %s: '%s'" % (err, src))
            else:
                retval = 0

            if sqlite_path:
                target = os.path.join(dest, sqlite_path)
                if not is_path_below(os.path.realpath(target),
                                     os.path.realpath(dest)):
                    raise AdminCommandError(_(
                        "SQLite backup path is outside the destination."))
                self.env.backup(target)
            elif prefix != 'sqlite' and not no_db:
                printout(_("Backing up database ..."))
                if not self._hotcopy_database_dump(dest, prefix):
                    retval = 1

        # Read the copied configuration only after releasing the live DB lock.
        if sqlite_path and not self._hotcopy_uses_sqlite_snapshot(dest, target):
            retval = 1
            printerr(_("SQLite snapshot saved at %(path)s. Before "
                       "opening the copy, set [trac] database in its "
                       "own local configuration to this snapshot using "
                       "an environment-relative path; keep the URI "
                       "options. The copied setting can open the "
                       "source database.", path=target))

        # An independent problem elsewhere in the copy must not suppress
        # the instructions for these links. No live database lock is held.
        try:
            unresolved = self._hotcopy_unresolved_links(dest)
        except OSError as e:
            retval = 1
            printerr(_("Could not check all attachment links in the copy: "
                       "%(error)s", error=str(e)))
        else:
            if unresolved:
                retval = 1
                printerr(_("These attachment paths are not independent of "
                           "the copy. Back up their targets separately and "
                           "redirect the links before using the copy:"))
                for path in unresolved:
                    printerr('  %s' % path)

        if unknown_uploads:
            retval = 1
            printerr(_("These possible temporary attachment files could "
                       "not be identified and were not copied:"))
            for path in sorted(unknown_uploads):
                printerr('  %s' % path)

        if skipped_junctions:
            retval = 1
            printerr(_("These directory junctions lead back to the "
                       "environment or to the copy, and were not copied:"))
            for path in sorted(skipped_junctions):
                printerr('  %s' % path)

        printout(_("Hotcopy done."))
        return 1 if journal_error is not None else retval

    @staticmethod
    def _hotcopy_uses_sqlite_snapshot(dest, target):
        # Relative [inherit] paths can resolve to a different configuration
        # after copying. Read the effective setting *there*. Never open the
        # copied Environment or connect to the configured database to test it.
        try:
            conf = os.path.realpath(os.path.join(dest, 'conf'))
            config = Configuration(os.path.join(conf, 'trac.ini'))
            if not config.exists:
                return False
            uri = config.get('trac', 'database')
            if not uri.startswith('sqlite:'):
                return False
            configured = parse_connection_uri(uri)[1]['path']
            return (configured != ':memory:' and not os.path.isabs(configured)
                    and os.path.normcase(os.path.realpath(
                        os.path.join(dest, configured))) ==
                    os.path.normcase(os.path.realpath(target)))
        except (ConfigParserError, OSError, RecursionError, TracError, ValueError):
            # A broken or cyclic copied configuration isn't usable. Keep the
            # snapshot and don't print parser errors (they can contain secrets).
            return False

    def _hotcopy_database_dump(self, dest, prefix):
        # A connector may append a suffix (PostgreSQL writes .sql.gz).
        # Never hand the dumper a path through a link copied from the live
        # tree: create the dump privately, then use its actual filename.
        root = Path(dest).resolve()
        stage = Path(mkdtemp(prefix='hotcopy-db-', dir=root))
        keep = False
        try:
            dumped = Path(self.env.backup(str(stage / ('%s-db-backup.sql'
                                                       % prefix))))
            if dumped.parent != stage or dumped.is_symlink() or not \
                    dumped.is_file():
                raise AdminCommandError(_("Unexpected database dump output."))
            # pg_dump and mysqldump may create a world-readable file under
            # a typical umask. Keep the dump private when it leaves stage.
            if os.name != 'nt':
                dumped.chmod(0o600)
            keep = True
            target = root / 'db' / dumped.name
            try:
                if not target.is_symlink() and target.resolve().is_relative_to(
                        root) and (not target.exists() or target.is_file()):
                    target.parent.mkdir(exist_ok=True)
                    os.replace(dumped, target)
                    keep = False
                    return True
            except OSError as e:
                printerr(_("Could not install the database dump: %(error)s",
                           error=str(e)))
            printerr(_("Database dump kept separately in the copy at "
                       "%(path)s; use this file when restoring.", path=dumped))
            return False
        finally:
            if not keep:
                shutil.rmtree(stage)

    def _do_upgrade(self, no_backup=None):
        if no_backup not in (None, '-b', '--no-backup'):
            raise AdminCommandError(_("Invalid arguments"), show_usage=True)

        if not self.env.needs_upgrade():
            printout(_("Database is up to date, no upgrade necessary."))
            return

        try:
            self.env.upgrade(backup=no_backup is None)
        except BackupError as e:
            printerr(_("The pre-upgrade backup failed.\nUse '--no-backup' to "
                       "upgrade without doing a backup.\n"))
            raise e.args[0]
        except Exception:
            printerr(_("The upgrade failed. Please fix the issue and try "
                       "again.\n"))
            raise

        printout(_('Upgrade done.\n\n'
                   'You may want to upgrade the Trac documentation now by '
                   'running:\n\n  trac-admin "%(path)s" wiki upgrade',
                   path=path_to_unicode(self.env.path)))

    # Internal methods

    def _do_convert_db_in_new_env(self, dst_dburi, env_path):
        try:
            os.rmdir(env_path)  # remove directory if it's empty
        except OSError:
            pass
        if os.path.exists(env_path) or os.path.lexists(env_path):
            printferr("Cannot create Trac environment: %s: File exists",
                      env_path)
            return 1

        dst_env = self._create_env(env_path, dst_dburi)
        dbm = DatabaseManager(self.env)
        src_dburi = dbm.connection_uri
        src_db = dbm.get_connection()
        dst_db = DatabaseManager(dst_env).get_connection()
        self._copy_tables(dst_env, src_db, dst_db, src_dburi, dst_dburi)
        self._copy_directories(dst_env)

    def _do_convert_db_in_place(self, dst_dburi):
        dbm = DatabaseManager(self.env)
        src_dburi = dbm.connection_uri
        if src_dburi == dst_dburi:
            printferr("Source database and destination database are the "
                      "same: %s", dst_dburi)
            return 1

        schema, params = parse_connection_uri(dst_dburi)
        staging_uri = dst_dburi
        if schema == 'sqlite':
            if params['path'] == ':memory:':
                raise TracError(_(
                    "A file-backed SQLite database is required."))
            dbpath = os.path.join(self.env.path, params['path'])
            self._check_sqlite_destination(dbpath)
            # Never create the real target while building the temporary
            # environment. Keep connection options, not the output path.
            staging_uri = 'sqlite:db/trac.db'
            if '?' in dst_dburi:
                staging_uri += '?' + dst_dburi.split('?', 1)[1]

        env_path = mkdtemp(prefix='convert_db-',
                           dir=os.path.dirname(self.env.path))
        try:
            dst_env = self._create_env(env_path, staging_uri)
            try:
                dst_dbm = DatabaseManager(dst_env)
                with closing(dbm.get_connection()) as src_db, \
                        closing(dst_dbm.get_connection()) as dst_db:
                    self._copy_tables(dst_env, src_db, dst_db, src_dburi,
                                      dst_dburi)
            finally:
                dst_env.shutdown()
            if schema == 'sqlite':
                self._install_sqlite_database(
                    os.path.join(env_path, 'db', 'trac.db'), dbpath)
        finally:
            shutil.rmtree(env_path)

        backup_config_file(self.env, '.convert_db-%d' % int(time.time()))
        self.config.set('trac', 'database', dst_dburi)
        self.config.save()

    @staticmethod
    def _check_sqlite_destination(path):
        if os.path.lexists(path):
            raise TracError(_("Database already exists at %(path)s",
                              path=path))
        for suffix in ('-journal', '-wal', '-shm'):
            if os.path.lexists(path + suffix):
                raise TracError(_("File '%(name)s' exists",
                                  name=path + suffix))

    def _install_sqlite_database(self, source, destination):
        os.makedirs(os.path.dirname(destination), exist_ok=True)
        self._check_sqlite_destination(destination)
        # The target may have appeared during conversion. Never truncate it.
        created = None
        try:
            with open(source, 'rb') as src, open(destination, 'xb') as dst:
                created = os.fstat(dst.fileno())
                shutil.copyfileobj(src, dst)
            shutil.copymode(source, destination)
        except BaseException:
            # Include buffered close errors and Ctrl-C. Only remove a file
            # created by this copy, never another process's replacement.
            if created is not None:
                try:
                    if os.path.samestat(created, os.lstat(destination)):
                        os.unlink(destination)
                except FileNotFoundError:
                    pass
            raise

    def _create_env(self, env_path, dburi):
        parser = RawConfigParser()
        parser.read(self.env.config_file_path, 'utf-8')
        options = dict(((section, name), value)
                       for section in parser.sections()
                       for name, value in parser.items(section))
        options[('trac', 'database')] = dburi
        options = sorted((section, name, value) for (section, name), value
                                                in options.items())

        class MigrateEnvironment(Environment):
            abstract = True
            required = False

            def is_component_enabled(self, cls):
                name = self._component_name(cls)
                if not any(name.startswith(mod) for mod in
                           ('trac.', 'tracopt.')):
                    return False
                return Environment.is_component_enabled(self, cls)

        # create an environment without plugins
        env = MigrateEnvironment(env_path, create=True, options=options)
        env.shutdown()
        # copy plugins directory
        os.rmdir(env.plugins_dir)
        shutil.copytree(self.env.plugins_dir, env.plugins_dir)
        # create tables for plugins to upgrade in other process
        with Popen((sys.executable, '-m', 'trac.admin.console', env_path,
                    'upgrade'), stdin=PIPE, stdout=PIPE, stderr=PIPE,
                   close_fds=close_fds) as proc:
            stdout, stderr = proc.communicate(input='')
        if proc.returncode != 0:
            raise TracError("upgrade command failed (stdout %r, stderr %r)" %
                            (stdout, stderr))
        return Environment(env_path)

    def _copy_tables(self, dst_env, src_db, dst_db, src_dburi, dst_dburi):
        copy_tables(self.env, dst_env, src_db, dst_db, src_dburi, dst_dburi)

    def _copy_directories(self, dst_env):
        printfout("Copying directories:")
        for src in (self.env.files_dir, self.env.htdocs_dir,
                    self.env.templates_dir, self.env.plugins_dir):
            name = os.path.basename(src)
            dst = os.path.join(dst_env.path, name)
            printfout("  %s directory... ", name, newline=False)
            if os.path.isdir(dst):
                shutil.rmtree(dst)
            if os.path.isdir(src):
                shutil.copytree(src, dst)
            printfout("done.")
