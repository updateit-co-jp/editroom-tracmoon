Serve Trac over HTTPS
=====================

Expose the single project from the `installation guide <install.html>`__ over HTTPS.
You can let Apache2 manage certificates and redirect HTTP traffic, or let ``tracd`` accept TLS connections directly.
In either case, configure DNS for the public hostname and obtain a TLS certificate for that name that your users' browsers trust.

Configure the public Trac URL and cookies
-----------------------------------------

Set the following options in the existing ``[trac]`` section of ``/home/trac/udi-custom-trac/project/conf/trac.ini``.
Set ``base_url`` to the URL users will open. If users connect directly on port 8443, use ``https://trac.example.com:8443``.

.. code-block:: ini

   [trac]
   base_url = https://trac.example.com
   use_base_url_for_redirect = true
   secure_cookies = true

Serve HTTPS through Apache2
---------------------------

In this Ubuntu example, Apache2 accepts HTTPS on port 443 and forwards requests to ``127.0.0.1:8000`` on the same VM.
Use the ``trac.service`` unit from the installation guide: ``tracd`` listens on loopback, and authentication uses the same ``tracd --basic-auth`` configuration.

As the OS administrator, put the following virtual hosts in ``/etc/apache2/sites-available/trac.conf``.
Replace the hostname and certificate paths with your own. If you open port 80, use it to redirect to HTTPS as shown.

.. code-block:: apache

   <VirtualHost *:80>
       ServerName trac.example.com
       Redirect permanent / https://trac.example.com/
   </VirtualHost>

   <VirtualHost *:443>
       ServerName trac.example.com
       SSLEngine on
       SSLCertificateFile /etc/ssl/certs/trac-fullchain.pem
       SSLCertificateKeyFile /etc/ssl/private/trac-key.pem

       ProxyRequests Off
       ProxyPreserveHost On
       ProxyPass        / http://127.0.0.1:8000/
       ProxyPassReverse / http://127.0.0.1:8000/
   </VirtualHost>

.. code-block:: sh

   sudo a2enmod ssl proxy proxy_http alias
   sudo a2ensite trac.conf
   sudo apache2ctl configtest
   sudo systemctl restart trac.service
   sudo systemctl reload apache2

Allow inbound traffic on port 443 and, if you use the redirect, port 80. Reload Apache2 after renewing the certificate.
For details, see the `Apache reverse proxy guide <https://httpd.apache.org/docs/2.4/howto/reverse_proxy.html>`__.

Serve HTTPS with Trac alone
---------------------------

Use the ``tracd`` options ``--protocol https``, ``--certfile`` and ``--keyfile``.
Put the server certificate and any required intermediate certificates in the certificate file in PEM format.
Store the private key where the ``trac`` service account can read it, and restrict access to that account and the OS administrator.
In this example, the server listens on port 8443. ``0.0.0.0`` means all IPv4 interfaces. Set the listening address and firewall to match the intended audience.

As the OS administrator, run ``sudo systemctl edit trac.service`` and override the existing startup command as shown below.
The empty ``ExecStart=`` clears the previous command; the next line sets the HTTPS command.

.. code-block::

   [Service]
   ExecStart=
   ExecStart=/home/trac/.local/bin/uv run --no-project --no-python-downloads tracd --protocol https --certfile /etc/trac/tls/fullchain.pem --keyfile /etc/trac/tls/privkey.pem --hostname 0.0.0.0 --port 8443 --single-env --basic-auth=project,/home/trac/udi-custom-trac/htpasswd,Trac /home/trac/udi-custom-trac/project

To use the standard port 443, check that it is free and change the option to ``--port 443``.
If ordinary users cannot bind to port 443, add the following to the same ``[Service]`` section to allow the service running as ``User=trac`` to bind to low-numbered ports.

.. code-block::

   AmbientCapabilities=CAP_NET_BIND_SERVICE
   CapabilityBoundingSet=CAP_NET_BIND_SERVICE

.. code-block:: sh

   sudo systemctl daemon-reload
   sudo systemctl restart trac.service
   sudo systemctl status trac.service
   sudo journalctl -u trac.service -n 50

Give users the HTTPS URL; this port serves HTTPS only.
After renewing the certificate, put the updated certificate and private key in the configured locations and restart ``trac.service``.
To see the available startup options, run ``uv run --no-project tracd --help`` as the ``trac`` user.

Check the public service
------------------------

- Open the public URL in a browser and check the certificate hostname, expiration date and chain of trust.
- Check that login redirects to the public URL, and that you can log out, create a ticket, and upload and retrieve an attachment.
- If you use Apache2, check that another host cannot connect directly to the Trac backend port.
