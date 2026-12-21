# -*- coding: utf-8 -*-
#
# Copyright (C) 2014-2026 Edgewall Software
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

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from xml.etree import ElementTree

from trac.config import ConfigurationError
from trac.perm import PermissionSystem
from trac.test import EnvironmentStub, MockRequest, makeSuite
from trac.ticket.api import TicketSystem
from trac.ticket.batch import BatchModifyModule
from trac.ticket.default_workflow import ConfigurableTicketWorkflow
from trac.ticket.model import Component, Ticket
from trac.ticket.test import insert_ticket
from trac.ticket.web_ui import TicketModule
from trac.util import create_file
from trac.util.datefmt import to_utimestamp
from trac.web.api import RequestDone
from trac.web.chrome import web_context
from trac.wiki.formatter import format_to_html
from tracopt.perm.authz_policy import AuthzPolicy


class ConfigurableTicketWorkflowTestCase(unittest.TestCase):

    def setUp(self):
        self.env = EnvironmentStub()
        config = self.env.config
        config.set('ticket-workflow', 'change_owner', 'new -> new')
        config.set('ticket-workflow', 'change_owner.operations', 'set_owner')
        self.ctlr = TicketSystem(self.env).action_controllers[0]
        self.ticket_module = TicketModule(self.env)

    def tearDown(self):
        self.env.reset_db()

    def _add_component(self, name='test', owner='owner1'):
        component = Component(self.env)
        component.name = name
        component.owner = owner
        component.insert()

    def _reload_workflow(self):
        self.ctlr.actions = self.ctlr.get_all_actions()

    def test_get_all_actions_custom_attribute(self):
        """Custom attribute in ticket-workflow."""
        config = self.env.config['ticket-workflow']
        config.set('resolve.set_milestone', 'reject')
        all_actions = self.ctlr.get_all_actions()

        resolve_action = None
        for name, attrs in all_actions.items():
            if name == 'resolve':
                resolve_action = attrs

        self.assertIsNotNone(resolve_action)
        self.assertIn('set_milestone', list(resolve_action))
        self.assertEqual('reject', resolve_action['set_milestone'])

    def test_workflow_graph_with_configured_resolutions(self):
        import runpy
        script = os.path.join(os.path.dirname(__file__), '..', '..', '..',
                              'contrib', 'workflow', 'workflow_parser.py')
        if not os.path.isfile(script):
            self.skipTest('contrib workflow tools are not installed')
        render = runpy.run_path(script)['actions2graphviz']
        config = self.env.config['ticket-workflow']
        config.set('finish', 'new -> closed')
        config.set('finish.operations', 'set_resolution')
        for option, label in (('fixed', '(fixed)'),
                              ('invalid,wontfix', '(invalid, wontfix)'),
                              ('', '')):
            with self.subTest(option=option):
                config.set('finish.set_resolution', option)
                graph = render(self.ctlr.get_all_actions(), show_ops=True)
                edge = next(line for line in graph if 'label="finish' in line)
                expected = r'finish\nset_resolution'
                if label:
                    expected += r'\n' + label
                self.assertIn('label="%s"' % expected, edge)

    def test_owner_from_component(self):
        """Verify that the owner of a new ticket is set to the owner
        of the component.
        """
        self._add_component('component3', 'cowner3')

        req = MockRequest(self.env, method='POST', args={
            'field_reporter': 'reporter1',
            'field_summary': 'the summary',
            'field_component': 'component3',
        })
        self.assertRaises(RequestDone, self.ticket_module.process_request, req)
        ticket = Ticket(self.env, 1)

        self.assertEqual('component3', ticket['component'])
        self.assertEqual('cowner3', ticket['owner'])

    def test_component_change(self):
        """New ticket owner is updated when the component is changed.
        """
        self._add_component('component3', 'cowner3')
        self._add_component('component4', 'cowner4')

        ticket = insert_ticket(self.env, reporter='reporter1',
                               summary='the summary', component='component3',
                               owner='cowner3', status='new')

        req = MockRequest(self.env, method='POST', args={
            'id': ticket.id,
            'field_component': 'component4',
            'submit': True,
            'action': 'leave',
            'view_time': str(to_utimestamp(ticket['changetime'])),
        })
        self.assertRaises(RequestDone, self.ticket_module.process_request, req)
        ticket = Ticket(self.env, ticket.id)

        self.assertEqual('component4', ticket['component'])
        self.assertEqual('cowner4', ticket['owner'])

    def test_component_change_and_owner_change(self):
        """New ticket owner is not updated if owner is explicitly
        changed.
        """
        self._add_component('component3', 'cowner3')
        self._add_component('component4', 'cowner4')

        ticket = insert_ticket(self.env, reporter='reporter1',
                               summary='the summary', component='component3',
                               status='new')

        req = MockRequest(self.env, method='POST', args={
            'id': ticket.id,
            'field_component': 'component4',
            'submit': True,
            'action': 'change_owner',
            'action_change_owner_reassign_owner': 'owner1',
            'view_time': str(to_utimestamp(ticket['changetime'])),
        })
        self.assertRaises(RequestDone, self.ticket_module.process_request, req)
        ticket = Ticket(self.env, ticket.id)

        self.assertEqual('component4', ticket['component'])
        self.assertEqual('owner1', ticket['owner'])

    def test_old_owner_not_old_component_owner(self):
        """New ticket owner is not updated if old owner is not the owner
        of the old component.
        """
        self._add_component('component3', 'cowner3')
        self._add_component('component4', 'cowner4')

        ticket = insert_ticket(self.env, reporter='reporter1',
                               summary='the summary', component='component3',
                               owner='owner1', status='new')

        req = MockRequest(self.env, method='POST', args={
            'id': ticket.id,
            'field_component': 'component4',
            'submit': True,
            'action': 'leave',
            'view_time': str(to_utimestamp(ticket['changetime'])),
        })
        self.assertRaises(RequestDone, self.ticket_module.process_request, req)
        ticket = Ticket(self.env, ticket.id)

        self.assertEqual('component4', ticket['component'])
        self.assertEqual('owner1', ticket['owner'])

    def test_new_component_has_no_owner(self):
        """Ticket is not disowned when the component is changed to a
        component with no owner.
        """
        self._add_component('component3', 'cowner3')
        self._add_component('component4', '')

        ticket = insert_ticket(self.env, reporter='reporter1',
                               summary='the summary', component='component3',
                               owner='cowner3', status='new')

        req = MockRequest(self.env, method='POST', args={
            'id': ticket.id,
            'field_component': 'component4',
            'submit': True,
            'action': 'leave',
            'view_time': str(to_utimestamp(ticket['changetime'])),
        })
        self.assertRaises(RequestDone, self.ticket_module.process_request, req)
        ticket = Ticket(self.env, ticket.id)

        self.assertEqual('component4', ticket['component'])
        self.assertEqual('cowner3', ticket['owner'])

    def _test_get_allowed_owners(self):
        ticket = insert_ticket(self.env, summary='Ticket 1')
        self.env.insert_users([('user1', None, None, 1),
                               ('user2', None, None, 1),
                               ('user3', None, None, 1)])
        ps = PermissionSystem(self.env)
        for user in ('user1', 'user3'):
            ps.grant_permission(user, 'TICKET_MODIFY')
        self.env.config.set('ticket', 'restrict_owner', True)
        return ticket

    def test_get_allowed_owners_returns_set_owner_list(self):
        """Users specified in `set_owner` for the action are returned."""
        req = None
        action = {'set_owner': ['user4', 'user5']}
        ticket = self._test_get_allowed_owners()
        self.assertEqual(['user4', 'user5'],
                         self.ctlr.get_allowed_owners(req, ticket, action))

    def test_get_allowed_owners_returns_user_with_ticket_modify(self):
        """Users with TICKET_MODIFY are are returned if `set_owner` is
        not specified for the action.
        """
        req = None
        action = {}
        ticket = self._test_get_allowed_owners()
        self.assertEqual(['user1', 'user3'],
                         self.ctlr.get_allowed_owners(req, ticket, action))

    def test_status_change_with_operation(self):
        """Status change with operation."""
        ticket = Ticket(self.env)
        ticket['new'] = 'status1'
        ticket['owner'] = 'user1'
        ticket.insert()
        req = MockRequest(self.env, path_info='/ticket', authname='user2',
                          method='POST')

        label, control, hints = \
            self.ctlr.render_ticket_action_control(req, ticket, 'accept')

        self.assertEqual('accept', label)
        self.assertEqual('', str(control))
        self.assertEqual("The owner will be <span class=\"trac-author-user\">"
                         "user2</span>. The status will be 'accepted'.",
                         str(hints))

    def test_status_change_with_no_operation(self):
        """Existing ticket status change with no operation."""
        config = self.env.config
        config.set('ticket-workflow', 'change_status', 'status1 -> status2')
        self._reload_workflow()
        ticket = Ticket(self.env)
        ticket['status'] = 'status1'
        ticket.insert()
        req = MockRequest(self.env, path_info='/ticket', method='POST')

        label, control, hints = \
            self.ctlr.render_ticket_action_control(req, ticket,
                                                   'change_status')

        self.assertEqual('change status', label)
        self.assertEqual('', str(control))
        self.assertEqual("Next status will be 'status2'.", str(hints))

    def test_new_ticket_status_change_with_no_operation(self):
        """New ticket status change with no operation."""
        config = self.env.config
        config.set('ticket-workflow', 'change_status', '<none> -> status1')
        self._reload_workflow()
        ticket = Ticket(self.env)
        req = MockRequest(self.env, path_info='/newticket', method='POST')

        label, control, hints = \
            self.ctlr.render_ticket_action_control(req, ticket,
                                                   'change_status')

        self.assertEqual('change status', label)
        self.assertEqual('', str(control))
        self.assertEqual("The status will be 'status1'.", str(hints))

    def test_operation_with_no_status_change(self):
        """Operation with no status change."""
        config = self.env.config
        config.set('ticket-workflow', 'change_owner', 'closed -> closed')
        config.set('ticket-workflow', 'change_owner.operations', 'set_owner')

        self._reload_workflow()
        ticket = Ticket(self.env)
        ticket['status'] = 'closed'
        ticket['owner'] = 'user2'
        ticket.insert()
        req = MockRequest(self.env, path_info='/ticket', method='POST',
                          authname='user1')

        label, control, hints = \
            self.ctlr.render_ticket_action_control(req, ticket,
                                                   'change_owner')

        self.assertEqual('change owner', label)
        self.assertEqual(
            'to <input id="action_change_owner_reassign_owner" '
            'name="action_change_owner_reassign_owner" type="text" '
            'value="user1" />', str(control))
        self.assertEqual(
            'The owner will be changed from <span class="trac-author">'
            'user2</span> to the specified user.', str(hints))

    def test_transition_to_star(self):
        """Action not rendered by CTW for transition to *

        AdvancedTicketWorkflow uses the behavior for the triage operation
        (see #12823)
        """
        config = self.env.config
        config.set('ticket-workflow', 'create_and_triage', '<none> -> *')
        config.set('ticket-workflow', 'create_and_triage.operations', 'triage')
        self._reload_workflow()
        ticket = Ticket(self.env)
        req = MockRequest(self.env, path_info='/newticket', method='POST')

        actions = self.ctlr.get_ticket_actions(req, ticket)

        # create_and_triage not in actions
        self.assertEqual({(1, 'create'), (0, 'create_and_assign')},
                         set(actions))

    def test_transition_to_star_with_leave_operation(self):
        """Action is rendered by CTW for transition to * with leave_status
        """
        config = self.env.config
        config.set('ticket-workflow', 'change_owner', 'assigned,closed -> *')
        config.set('ticket-workflow', 'change_owner.operations',
                   'leave_status,set_owner')
        self._reload_workflow()
        status = ['assigned', 'closed']
        for s in status:
            ticket = Ticket(self.env)
            ticket['status'] = s
            ticket['owner'] = 'user2'
            ticket.insert()
            req = MockRequest(self.env, path_info='/ticket', method='POST',
                              authname='user1')

            label, control, hints = \
                self.ctlr.render_ticket_action_control(req, ticket,
                                                       'change_owner')
            self.assertEqual('change owner', label)
            self.assertEqual(
                'to <input id="action_change_owner_reassign_owner" '
                'name="action_change_owner_reassign_owner" type="text" '
                'value="user1" />', str(control))
            self.assertEqual(
                'The owner will be changed from <span class="trac-author">'
                'user2</span> to the specified user.', str(hints))

    def test_leave_operation(self):
        ticket = Ticket(self.env)
        ticket['status'] = 'assigned'
        ticket['owner'] = 'user2'
        ticket.insert()
        req = MockRequest(self.env, path_info='/ticket', method='POST',
                          authname='user1')

        label, control, hints = \
            self.ctlr.render_ticket_action_control(req, ticket, 'leave')

        self.assertEqual('leave', label)
        self.assertEqual('as assigned', str(control))
        self.assertEqual('The owner will remain <span class="trac-author">'
                         'user2</span>.', str(hints))

    def test_get_actions_by_operation_for_req(self):
        """Request with no permission checking."""
        req = MockRequest(self.env, path_info='/ticket/1')
        ticket = insert_ticket(self.env, status='new')
        actions = self.ctlr.get_actions_by_operation_for_req(req, ticket,
                                                             'set_owner')
        self.assertEqual([(0, 'change_owner'), (0, 'reassign')],
                         sorted(actions))

    def test_get_actions_by_operation_for_req_with_ticket_modify(self):
        """User without TICKET_MODIFY won't have reassign action."""
        req = MockRequest(self.env, authname='user1', path_info='/ticket/1')
        ticket = insert_ticket(self.env, status='new')
        actions = self.ctlr.get_actions_by_operation_for_req(req, ticket,
                                                             'set_owner')
        self.assertEqual([(0, 'change_owner')], sorted(actions))

    def test_get_actions_by_operation_for_req_without_ticket_modify(self):
        """User with TICKET_MODIFY will have reassign action."""
        PermissionSystem(self.env).grant_permission('user1', 'TICKET_MODIFY')
        req = MockRequest(self.env, authname='user1', path_info='/ticket/1')
        ticket = insert_ticket(self.env, status='new')
        actions = self.ctlr.get_actions_by_operation_for_req(req, ticket,
                                                             'set_owner')
        self.assertEqual([(0, 'change_owner'), (0, 'reassign')],
                         sorted(actions))


class ResetActionTestCase(unittest.TestCase):

    def setUp(self):
        self.env = EnvironmentStub(default_data=True)
        self.perm_sys = PermissionSystem(self.env)
        self.ctlr = TicketSystem(self.env).action_controllers[0]
        self.req1 = MockRequest(self.env, authname='user1')
        self.req2 = MockRequest(self.env, authname='user2')
        self.ticket = insert_ticket(self.env, status='invalid')

    def tearDown(self):
        self.env.reset_db()

    def _reload_workflow(self):
        self.ctlr.actions = self.ctlr.get_all_actions()

    def test_default_reset_action(self):
        """Default reset action."""
        self.perm_sys.grant_permission('user2', 'TICKET_ADMIN')
        self._reload_workflow()

        actions1 = self.ctlr.get_ticket_actions(self.req1, self.ticket)
        actions2 = self.ctlr.get_ticket_actions(self.req2, self.ticket)
        chgs2 = self.ctlr.get_ticket_changes(self.req2, self.ticket, '_reset')

        self.assertEqual(1, len(actions1))
        self.assertNotIn((0, '_reset'), actions1)
        self.assertEqual(2, len(actions2))
        self.assertIn((0, '_reset'), actions2)
        self.assertEqual('new', chgs2['status'])

    def test_default_reset_action_without_new_state(self):
        """Default reset action not available when no new state."""
        self.perm_sys.grant_permission('user2', 'TICKET_ADMIN')
        config = self.env.config
        # Replace 'new' state with 'untriaged'
        config.set('ticket-workflow', 'create',
                   '<none> -> untriaged')
        config.set('ticket-workflow', 'accept',
                   'untriaged,assigned,accepted,reopened -> accepted')
        config.set('ticket-workflow', 'resolve',
                   'untriaged,assigned,accepted,reopened -> closed')
        config.set('ticket-workflow', 'reassign',
                   'untriaged,assigned,accepted,reopened -> assigned')
        self._reload_workflow()

        actions = self.ctlr.get_ticket_actions(self.req2, self.ticket)

        self.assertEqual(1, len(actions))
        self.assertNotIn((0, '_reset'), actions)

    def test_custom_reset_action(self):
        """Custom reset action in [ticket-workflow] section."""
        config = self.env.config['ticket-workflow']
        config.set('_reset', '-> review')
        config.set('_reset.operations', 'reset_workflow')
        config.set('_reset.permissions', 'TICKET_BATCH_MODIFY')
        config.set('_reset.default', 2)
        self.perm_sys.grant_permission('user2', 'TICKET_BATCH_MODIFY')
        self._reload_workflow()

        actions1 = self.ctlr.get_ticket_actions(self.req1, self.ticket)
        actions2 = self.ctlr.get_ticket_actions(self.req2, self.ticket)
        chgs2 = self.ctlr.get_ticket_changes(self.req2, self.ticket, '_reset')

        self.assertEqual(1, len(actions1))
        self.assertNotIn((2, '_reset'), actions1)
        self.assertEqual(2, len(actions2))
        self.assertIn((2, '_reset'), actions2)
        self.assertEqual('review', chgs2['status'])


class SetOwnerAttributeTestCase(unittest.TestCase):

    def setUp(self):
        self.env = EnvironmentStub(default_data=True)
        self.perm_sys = PermissionSystem(self.env)
        self.ctlr = TicketSystem(self.env).action_controllers[0]
        self.ticket = insert_ticket(self.env, status='new')
        self.env.insert_users([
            (user, None, None) for user in ('user1', 'user2', 'user3', 'user4')
        ])
        permissions = [
            ('user1', 'TICKET_EDIT_CC'),
            ('user2', 'TICKET_EDIT_CC'),
            ('user2', 'TICKET_BATCH_MODIFY'),
            ('user3', 'TICKET_ADMIN'),
            ('user4', 'TICKET_VIEW'),
            ('user1', 'group1'),
            ('user2', 'group1'),
            ('user2', 'group2'),
            ('user3', 'group2'),
            ('user4', 'group3')
        ]
        for perm in permissions:
            self.perm_sys.grant_permission(*perm)
        self.req = MockRequest(self.env, authname='user1')
        self.expected = """\
to <select id="action_reassign_reassign_owner" \
name="action_reassign_reassign_owner"><option selected="selected" \
value="user1">user1</option><option value="user2">user2</option>\
<option value="user3">user3</option></select>"""

    def _reload_workflow(self):
        self.ctlr.actions = self.ctlr.get_all_actions()

    def tearDown(self):
        self.env.reset_db()

    def test_users(self):
        self.env.config.set('ticket-workflow', 'reassign.set_owner',
                            'user1, user2, user3')
        self._reload_workflow()

        args = self.req, self.ticket, 'reassign'
        label, control, hints = self.ctlr.render_ticket_action_control(*args)

        self.assertEqual(self.expected, str(control))

    def test_groups(self):
        self.env.config.set('ticket-workflow', 'reassign.set_owner',
                            'group1, group2')
        self._reload_workflow()

        args = self.req, self.ticket, 'reassign'
        label, control, hints = self.ctlr.render_ticket_action_control(*args)

        self.assertEqual(self.expected, str(control))

    def test_permission(self):
        self.env.config.set('ticket-workflow', 'reassign.set_owner',
                            'TICKET_EDIT_CC, TICKET_BATCH_MODIFY')
        self._reload_workflow()

        args = self.req, self.ticket, 'reassign'
        label, control, hints = self.ctlr.render_ticket_action_control(*args)

        self.assertEqual(self.expected, str(control))


class SetOwnerToSelfAttributeTestCase(unittest.TestCase):

    def setUp(self):
        self.env = EnvironmentStub(default_data=True)
        self.ctlr = TicketSystem(self.env).action_controllers[0]
        self.req = MockRequest(self.env, authname='user1')
        ps = PermissionSystem(self.env)
        for user in ('user1', 'user2'):
            ps.grant_permission(user, 'TICKET_MODIFY')
        self.env.insert_users([('user1', 'User 1', None),
                               ('user2', 'User 2', None)])

    def _get_ticket_actions(self, req, ticket):
        return [action[1] for action
                          in self.ctlr.get_ticket_actions(req, ticket)]

    def _reload_workflow(self):
        self.ctlr.actions = self.ctlr.get_all_actions()

    def _insert_ticket(self, status, owner, resolution=None):
        ticket = Ticket(self.env)
        ticket['status'] = status
        ticket['owner'] = owner
        if resolution:
            ticket['resolution'] = resolution
        ticket.insert()
        return ticket

    def test_owner_is_other(self):
        """Ticket owner is not auth'ed user.

        The workflow action is shown when the state will be changed by
        the action.
        """
        ticket = self._insert_ticket('accepted', 'user2')
        args = self.req, ticket, 'accept'

        label, control, hints = self.ctlr.render_ticket_action_control(*args)
        ticket_actions = self._get_ticket_actions(*args[0:2])

        self.assertIn('accept', ticket_actions)
        self.assertEqual(label, 'accept')
        self.assertEqual('', str(control))
        self.assertEqual('The owner will be changed from '
                         '<span class="trac-author">User 2</span> to '
                         '<span class="trac-author-user">User 1</span>.',
                         str(hints))

    def test_owner_is_self_and_state_change(self):
        """Ticket owner is auth'ed user with state change.

        The workflow action is shown when the state will be changed by the
        action, even when the ticket owner is the authenticated user.
        """
        ticket = self._insert_ticket('new', 'user1')
        args = self.req, ticket, 'accept'

        label, control, hints = self.ctlr.render_ticket_action_control(*args)
        ticket_actions = self._get_ticket_actions(*args[0:2])

        self.assertIn('accept', ticket_actions)
        self.assertEqual(label, 'accept')
        self.assertEqual('', str(control))
        self.assertEqual('The owner will remain <span class="trac-author-user">'
                         'User 1</span>. Next status will be \'accepted\'.',
                         str(hints))

    def test_owner_is_self_and_no_state_change(self):
        """Ticket owner is the auth'ed user and no state change.

        The ticket action is not in the list of available actions
        when the state will not be changed by the action and the ticket
        owner is the authenticated user.
        """
        ticket = self._insert_ticket('accepted', 'user1')
        args = self.req, ticket, 'accept'

        ticket_actions = self._get_ticket_actions(*args[0:2])

        self.assertNotIn('accept', ticket_actions)

    def test_owner_is_self_state_change_and_multiple_operations(self):
        """Ticket owner is auth'ed user, state change and multiple ops.

        The set_owner_to_self workflow hint is shown when the ticket status
        is changed by the action, even when the ticket owner is the
        authenticated user.
        """
        ticket = self._insert_ticket('new', 'user1')
        workflow = self.env.config['ticket-workflow']
        workflow.set('resolve_as_owner', '* -> closed')
        workflow.set('resolve_as_owner.operations',
                     'set_owner_to_self, set_resolution')
        workflow.set('resolve_as_owner.set_resolution', 'fixed')
        self._reload_workflow()
        args = self.req, ticket, 'resolve_as_owner'

        label, control, hints = self.ctlr.render_ticket_action_control(*args)
        ticket_actions = self._get_ticket_actions(*args[0:2])

        self.assertIn('resolve_as_owner', ticket_actions)
        self.assertEqual(label, 'resolve as owner')
        self.assertEqual(
            'as fixed<input id="action_resolve_as_owner_resolve_resolution" '
            'name="action_resolve_as_owner_resolve_resolution" type="hidden" '
            'value="fixed" />', str(control))
        self.assertEqual(
            "The owner will remain <span class=\"trac-author-user\">User 1"
            "</span>. The resolution will be set to fixed. Next status will "
            "be 'closed'.", str(hints))

    def test_owner_is_self_no_state_change_and_multiple_operations(self):
        """Ticket owner is auth'ed user, no state change and multiple ops.

        The set_owner_to_self workflow hint is not shown when the ticket
        state is not changed by the action and the ticket owner is the
        authenticated user.
        """
        ticket = self._insert_ticket('closed', 'user1', 'fixed')
        workflow = self.env.config['ticket-workflow']
        workflow.set('fix_resolution', 'closed -> closed')
        workflow.set('fix_resolution.operations',
                     'set_owner_to_self, set_resolution')
        workflow.set('fix_resolution.set_resolution', 'invalid')
        self._reload_workflow()
        args = self.req, ticket, 'fix_resolution'

        label, control, hints = self.ctlr.render_ticket_action_control(*args)
        ticket_actions = self._get_ticket_actions(*args[0:2])

        self.assertIn('fix_resolution', ticket_actions)
        self.assertEqual(label, 'fix resolution')
        self.assertEqual(
            'as invalid<input id="action_fix_resolution_resolve_resolution" '
            'name="action_fix_resolution_resolve_resolution" type="hidden" '
            'value="invalid" />', str(control))
        self.assertEqual("The resolution will be set to invalid.",
                         str(hints))


class RestrictOwnerTestCase(unittest.TestCase):

    def setUp(self):
        tmpdir = os.path.realpath(tempfile.gettempdir())
        self.env = EnvironmentStub(enable=['trac.*', AuthzPolicy], path=tmpdir)
        self.env.config.set('trac', 'permission_policies',
                            'AuthzPolicy, DefaultPermissionPolicy')
        self.env.config.set('ticket', 'restrict_owner', True)

        self.perm_sys = PermissionSystem(self.env)
        self.env.insert_users([('user1', 'User C', 'user1@example.org'),
                               ('user2', 'User A', 'user2@example.org'),
                               ('user3', 'User D', 'user3@example.org'),
                               ('user4', 'User B', 'user4@example.org')])
        self.perm_sys.grant_permission('user1', 'TICKET_MODIFY')
        self.perm_sys.grant_permission('user2', 'TICKET_VIEW')
        self.perm_sys.grant_permission('user3', 'TICKET_MODIFY')
        self.perm_sys.grant_permission('user4', 'TICKET_MODIFY')
        self.authz_file = os.path.join(tmpdir, 'trac-authz-policy')
        create_file(self.authz_file)
        self.env.config.set('authz_policy', 'authz_file', self.authz_file)
        self.ctlr = TicketSystem(self.env).action_controllers[0]
        self.req1 = MockRequest(self.env, authname='user1')
        self.ticket = insert_ticket(self.env, status='new')

    def tearDown(self):
        self.env.reset_db()
        os.remove(self.authz_file)

    def _reload_workflow(self):
        self.ctlr.actions = self.ctlr.get_all_actions()

    def test_set_owner(self):
        """Restricted owners list contains users with TICKET_MODIFY.
        """
        self.env.config.set('trac', 'show_full_names', False)

        ctrl = self.ctlr.render_ticket_action_control(self.req1, self.ticket,
                                                      'reassign')

        self.assertEqual('reassign', ctrl[0])
        self.assertIn('value="user1">user1</option>', str(ctrl[1]))
        self.assertNotIn('value="user2">user2</option>', str(ctrl[1]))
        self.assertIn('value="user3">user3</option>', str(ctrl[1]))
        self.assertIn('value="user4">user4</option>', str(ctrl[1]))

    def test_set_owner_fine_grained_permissions(self):
        """Fine-grained permission checks when populating the restricted
        owners list (#10833).
        """
        self.env.config.set('trac', 'show_full_names', False)
        create_file(self.authz_file, textwrap.dedent("""\
            [ticket:1]
            user4 = !TICKET_MODIFY
            """))

        ctrl = self.ctlr.render_ticket_action_control(self.req1, self.ticket,
                                                      'reassign')

        self.assertEqual('reassign', ctrl[0])
        self.assertIn('value="user1">user1</option>', str(ctrl[1]))
        self.assertNotIn('value="user2">user2</option>', str(ctrl[1]))
        self.assertIn('value="user3">user3</option>', str(ctrl[1]))
        self.assertNotIn('value="user4">user4</option>', str(ctrl[1]))

    def test_suggestions_respect_ticket_specific_denial(self):
        self.env.config.set('ticket', 'restrict_owner', False)
        create_file(self.authz_file, '[ticket:%s]\nuser4 = !TICKET_MODIFY\n'
                    % self.ticket.id)
        req = MockRequest(self.env, authname='user1',
                          path_info='/ticket/%s' % self.ticket.id)
        ctrl = self.ctlr.render_ticket_action_control(req, self.ticket,
                                                      'reassign')
        options = ElementTree.fromstring('<div>%s</div>' % ctrl[1])
        self.assertEqual({'user1', 'user3'},
                         {o.get('value') for o in options.findall('.//option')})

    def test_set_owner_show_fullnames(self):
        """Full names are sorted when [trac] show_full_names = True."""
        ctrl = self.ctlr.render_ticket_action_control(self.req1, self.ticket,
                                                      'reassign')

        self.assertEqual('reassign', ctrl[0])
        self.assertEqual("""\
to <select id="action_reassign_reassign_owner"\
 name="action_reassign_reassign_owner">\
<option value="user4">User B</option>\
<option selected="selected" value="user1">User C</option>\
<option value="user3">User D</option></select>\
""", str(ctrl[1]))


class OwnerSuggestionsTestCase(unittest.TestCase):

    def setUp(self):
        self.env = EnvironmentStub()
        self.ctlr = ConfigurableTicketWorkflow(self.env)
        self.ticket = insert_ticket(self.env, status='new')
        self.env.insert_users([
            ('first', '同名 & 山田', 'private@example.org'),
            ('second', '同名 & 山田', None), ('no-name', None, None),
            ('viewer', 'Not assignable', None),
            ('login@example.org', 'Address login', None),
            ('visitor', 'Guest session', None, 0)])
        self.perms = PermissionSystem(self.env)
        self.perms.grant_permission('assigners', 'TICKET_MODIFY')
        for user in ('first', 'second', 'no-name', 'login@example.org',
                     'visitor'):
            self.perms.grant_permission(user, 'assigners')
        self.perms.grant_permission('viewer', 'TICKET_VIEW')

    def tearDown(self):
        self.env.reset_db()

    def control(self, who='first', path=None, action='reassign', args=None):
        req = MockRequest(self.env, authname=who, args=args or {},
                          path_info=path or '/ticket/%s' % self.ticket.id)
        control = self.ctlr.render_ticket_action_control(req, self.ticket,
                                                         action)[1]
        return ElementTree.fromstring('<div>%s</div>' % control)

    def test_suggestions_preserve_identity_and_free_input(self):
        field = 'action_reassign_reassign_owner'
        control = self.control(args={field: 'not-in-list'})
        self.assertEqual('text', control.find('input').get('type'))
        self.assertEqual('not-in-list', control.find('input').get('value'))
        self.assertEqual(control.find('datalist').get('id'),
                         control.find('input').get('list'))
        self.assertEqual({'first': '同名 & 山田 (first)',
                          'second': '同名 & 山田 (second)',
                          'no-name': 'no-name'},
                         {o.get('value'): o.get('label')
                          for o in control.findall('datalist/option')})
        self.assertNotIn('private@example.org', ElementTree.tostring(
            control, encoding='unicode'))

    def test_selected_account_or_free_text_is_saved_unchanged(self):
        self.perms.grant_permission('first', 'TICKET_VIEW')
        field = self.control().find('input').get('name')
        options = self.control().findall('datalist/option')
        selected, = (o for o in options if o.get('label') == '同名 & 山田 (second)')
        for value in (selected.get('value'), 'unlisted-user'):
            req = MockRequest(self.env, authname='first', method='POST',
                              path_info='/ticket/%s' % self.ticket.id, args={
                'id': self.ticket.id, 'action': 'reassign', field: value,
                'submit': True,
                'view_time': str(to_utimestamp(self.ticket['changetime'])),
            })
            with self.assertRaises(RequestDone):
                TicketModule(self.env).process_request(req)
            self.ticket = Ticket(self.env, self.ticket.id)
            self.assertEqual(value, self.ticket['owner'])

    def test_display_settings_and_email_logins(self):
        self.env.config.set('trac', 'show_full_names', False)
        self.perms.grant_permission('first', 'EMAIL_VIEW')
        options = self.control().findall('datalist/option')
        self.assertIn('login@example.org', [o.get('value') for o in options])
        self.assertTrue(all(o.get('label') == o.get('value') for o in options))

    def test_no_disclosure_to_anonymous_or_view_only_or_batch(self):
        for who, path in [('anonymous', None), ('viewer', None),
                          ('first', '/query')]:
            with self.subTest(who=who, path=path):
                control = self.control(who, path)
                self.assertIsNone(control.find('datalist'))
                self.assertIsNone(control.find('input').get('list'))

    def test_newticket_uses_its_own_list(self):
        self.ticket = Ticket(self.env)
        control = self.control(path='/newticket', action='create_and_assign')
        self.assertEqual('action_create_and_assign_reassign_owner_suggestions',
                         control.find('input').get('list'))

    def test_restricted_or_fixed_owner_does_not_get_unrestricted_suggestions(self):
        workflow = self.env.config['ticket-workflow']
        for allowed, selector in [('viewer,first', 'select'),
                                  ('viewer', 'input')]:
            workflow.set('reassign.set_owner', allowed)
            self.ctlr.actions = self.ctlr.get_all_actions()
            control = self.control()
            self.assertIsNotNone(control.find(selector))
            self.assertIsNone(control.find('datalist'))
            self.assertNotIn('second', ElementTree.tostring(
                control, encoding='unicode'))

    def test_no_eligible_account_leaves_plain_input(self):
        self.perms.revoke_permission('assigners', 'TICKET_MODIFY')
        self.env.config.set('ticket-workflow', 'reassign.permissions',
                            'TICKET_VIEW')
        self.ctlr.actions = self.ctlr.get_all_actions()
        control = self.control('viewer')
        self.assertEqual('text', control.find('input').get('type'))
        self.assertIsNone(control.find('input').get('list'))
        self.assertIsNone(control.find('datalist'))


class SetResolutionAttributeTestCase(unittest.TestCase):

    def setUp(self):
        self.env = EnvironmentStub(default_data=True)
        for ctlr in TicketSystem(self.env).action_controllers:
            if isinstance(ctlr, ConfigurableTicketWorkflow):
                self.ctlr = ctlr

    def _reload_workflow(self):
        self.ctlr.actions = self.ctlr.get_all_actions()

    def test_empty_set_resolution(self):
        config = self.env.config['ticket-workflow']
        config.set('resolve.set_resolution', '')
        self._reload_workflow()
        ticket = Ticket(self.env)
        ticket.populate({'summary': '#12882', 'status': 'new'})
        ticket.insert()
        req = MockRequest(self.env, path_info='/ticket/%d' % ticket.id)
        try:
            self.ctlr.render_ticket_action_control(req, ticket, 'resolve')
            self.fail('ConfigurationError not raised')
        except ConfigurationError as e:
            self.assertIn('but none is defined', str(e))

    def test_undefined_resolutions(self):
        config = self.env.config['ticket-workflow']
        ticket = Ticket(self.env)
        ticket.populate({'summary': '#12882', 'status': 'new'})
        ticket.insert()
        req = MockRequest(self.env, path_info='/ticket/%d' % ticket.id)

        config.set('resolve.set_resolution',
                   'fixed,invalid,wontfix,,duplicate,worksforme,,,,,')
        self._reload_workflow()
        self.ctlr.render_ticket_action_control(req, ticket, 'resolve')

        config.set('resolve.set_resolution', 'undefined,fixed')
        self._reload_workflow()
        try:
            self.ctlr.render_ticket_action_control(req, ticket, 'resolve')
            self.fail('ConfigurationError not raised')
        except ConfigurationError as e:
            self.assertIn('but uses undefined resolutions', str(e))


class WorkflowMacroTestCase(unittest.TestCase):

    def setUp(self):
        self.env = EnvironmentStub()
        self.addCleanup(self.env.reset_db)

    def _render(self, text):
        req = MockRequest(self.env)
        html = str(format_to_html(self.env, web_context(req), text))
        return html, req.chrome['script_data']

    def test_custom_workflow(self):
        for text, size in (
            ('[[Workflow(move = new -> closed; move.label = Close)]]',
             (800, 600)),
            ("""{{{#!Workflow width=480 height=270
move = new -> closed
move.label = Close
}}}""", ('480', '270')),
        ):
            with self.subTest(text=text):
                html, script_data = self._render(text)
                self.assertIn('class="trac-workflow-graph trac-noscript"',
                              html)
                graph, = [value for key, value in script_data.items()
                          if key.startswith('graph_')]
                self.assertEqual(size, (graph['width'], graph['height']))
                self.assertEqual(['Close'], graph['actions'])
                (source, target, action), = graph['edges']
                self.assertEqual(('new', 'closed', 0),
                                 (graph['nodes'][source],
                                  graph['nodes'][target], action))

    def test_invalid_custom_workflow(self):
        for text, kind in (
            ('[[Workflow(invalid configuration)]]', 'Macro'),
            ('{{{#!Workflow\ninvalid configuration\n}}}', 'Processor'),
        ):
            with self.subTest(text=text):
                html, script_data = self._render(text)
                self.assertIn('<strong>%s Workflow' % kind, html)
                self.assertIn('contains parsing errors', html)
                self.assertFalse(any(key.startswith('graph_')
                                     for key in script_data))


class WorkflowCommandTestCase(unittest.TestCase):

    tools = Path(__file__).resolve().parents[3] / 'contrib' / 'workflow'
    workflow = '[ticket-workflow]\ncreate = <none> -> new\n'

    def setUp(self):
        if not (self.tools / 'workflow_parser.py').is_file():
            self.skipTest('contrib workflow tools are not installed')
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.cwd = Path(directory.name)
        self.env = os.environ.copy()
        self.env['PYTHONPATH'] = os.pathsep.join(
            [str(self.tools.parents[1]), self.env.get('PYTHONPATH', '')])

    def _show(self, *args):
        if (os.name != 'posix' or sys.platform == 'cygwin'
                or not shutil.which('bash')):
            self.skipTest('requires the Unix showworkflow wrapper')
        # Never start Graphviz or a desktop viewer in the test suite.
        for name in ('dot', 'kpdf', 'okular', 'evince'):
            stub = self.cwd / name
            stub.write_text('#!/bin/sh\necho "$@" >> calls\n')
            stub.chmod(0o755)
        self.env['PATH'] = os.pathsep.join(
            [str(self.cwd), os.path.dirname(sys.executable), self.env['PATH']])
        return subprocess.run(['bash', self.tools / 'showworkflow', *args],
                              cwd=self.cwd, env=self.env, capture_output=True)

    def test_reject_extra_configs_before_writing(self):
        for args in (['a.ini', 'b.ini'], ['a.ini', 'b.ini', 'c.ini'],
                     ['--', 'a.ini', 'b.ini']):
            with self.subTest(args=args):
                (self.cwd / 'calls').unlink(missing_ok=True)
                paths = [self.cwd / name for name in set(args + ['--'])]
                for path in paths:
                    path.write_text(self.workflow)
                result = self._show(*args)
                self.assertNotEqual(0, result.returncode)
                for path in paths:
                    self.assertEqual(self.workflow, path.read_text())
                self.assertFalse((self.cwd / 'calls').exists())

    def test_parser_rejects_extra_argument_before_writing(self):
        (self.cwd / 'a.ini').write_text(self.workflow)
        output = self.cwd / 'previous.dot'
        output.write_text('saved')
        result = subprocess.run([sys.executable, self.tools / 'workflow_parser.py',
                                 'a.ini', 'previous.dot', 'extra.ini'],
                                cwd=self.cwd, env=self.env, capture_output=True)
        self.assertNotEqual(0, result.returncode)
        self.assertEqual('saved', output.read_text())

    def test_leading_dash_passed_as_a_path(self):
        (self.cwd / '-a.ini').write_text(self.workflow)
        result = self._show('-op', '--', '-a.ini')
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertIn(b'digraph G', result.stdout)
        calls = (self.cwd / 'calls').read_text().splitlines()
        self.assertEqual(['-T ps -o ./-a.ps ./-a.dot',
                          '-T pdf -o ./-a.pdf ./-a.dot', './-a.pdf'], calls)


def test_suite():
    suite = unittest.TestSuite()
    suite.addTest(makeSuite(ConfigurableTicketWorkflowTestCase))
    suite.addTest(makeSuite(ResetActionTestCase))
    suite.addTest(makeSuite(SetOwnerAttributeTestCase))
    suite.addTest(makeSuite(SetOwnerToSelfAttributeTestCase))
    suite.addTest(makeSuite(RestrictOwnerTestCase))
    suite.addTest(makeSuite(OwnerSuggestionsTestCase))
    suite.addTest(makeSuite(SetResolutionAttributeTestCase))
    suite.addTest(makeSuite(WorkflowMacroTestCase))
    suite.addTest(makeSuite(WorkflowCommandTestCase))
    return suite


if __name__ == '__main__':
    unittest.main(defaultTest='test_suite')
