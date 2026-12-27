# Copyright (c) 2026 Axara Pty Ltd.
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
Database Monitor
Monitors database health (MongoDB, MySQL, PostgreSQL, Redis, Oracle, SQL Server)

Redis, Oracle and SQL Server checks connect, log in and run a trivial command (PING,
SELECT 1 FROM dual, SELECT 1), report the connection time and server version, and add a few
statistics when the account is allowed to read them (a missing privilege never fails the
check). Their config:
    host, port, user, password, timeout_seconds
    database          Oracle: service name; SQL Server: database (optional)
    db_index          Redis database number (0-15)
    instance          SQL Server named instance (resolved through SQL Browser; port unused)
    tls               connect with TLS (Redis rediss, Oracle TCPS, SQL Server encryption)
    tls_trust_server_certificate   accept the server's certificate without checking it
    tls_ca_file       CA bundle (PEM) on the agent host; default: the system/certifi bundle
"""
import ssl
import threading
import time
from typing import Dict, Any, Optional
from .base_monitor import BaseMonitor
import logging

logger = logging.getLogger(__name__)

# Serialises SQL Server connections that trust any certificate (see _mssql_connect).
_MSSQL_TLS_LOCK = threading.Lock()

__version__ = "1.3.0"


class DatabaseMonitor(BaseMonitor):
    """
    Monitor database health
    Supports MongoDB, MySQL, PostgreSQL, Redis, Oracle, SQL Server
    """

    UNIT = "boolean"
    
    def check(self) -> Dict[str, Any]:
        """
        Check database health based on subtype
        
        Returns:
            Result dict with database metrics
        """
        try:
            config = self.config.get('config', {})
            subtype = self.config.get('subtype')  # mongodb, mysql, postgres, redis, oracle, mssql

            if subtype == 'redis':
                return self._check_redis(config)
            elif subtype == 'oracle':
                return self._check_oracle(config)
            elif subtype == 'mssql':
                return self._check_mssql(config)
            elif subtype == 'mongodb':
                return self._check_mongodb(config)
            elif subtype == 'mysql':
                return self._check_mysql(config)
            elif subtype == 'postgres':
                return self._check_postgres(config)
            else:
                return self.create_result(
                    name='db_health',
                    value=0,
                    status='error',
                    details={'error': f'Unknown database subtype: {subtype}'}
                )
                
        except Exception as e:
            return self.handle_error(e)
    
    # ------------------------------------------------------------ Redis, Oracle, SQL Server

    def _finish(self, engine: str, label: str, connection_time_ms: float, details: Dict) -> Dict[str, Any]:
        """Result of a successful check: status from the connection-time thresholds.

        Args:
            engine: Result name prefix (redis, oracle, mssql).
            label: Engine name for messages.
            connection_time_ms: Connect + login time.
            details: Engine details (version, statistics).

        Returns:
            Result dict.
        """
        ct = self.threshold_config.get('connection_time_ms') or {}
        status = self.evaluate_threshold(connection_time_ms, ct) if ct else 'pass'
        details = {'connection_time_ms': round(connection_time_ms, 1), **details}
        if status != 'pass':
            level = 'critical' if status == 'fail' else 'warning'
            details['failure_reason'] = (
                f"{label} connection time {connection_time_ms:.1f}ms in {self.name} exceeded "
                f"consecutively {self.config.get('consecutive_failures', 3)} times {level} "
                f"threshold of {ct.get(level)}ms")
        return self.create_result(name=f'{engine}_health', value=1, status=status, details=details)

    def _failed(self, engine: str, label: str, err) -> Dict[str, Any]:
        """Result of a failed connection or login.

        Args:
            engine: Result name prefix.
            label: Engine name for messages.
            err: The exception or message.

        Returns:
            Result dict with status 'fail'.
        """
        return self.create_result(name=f'{engine}_health', value=0, status='fail',
                                  details={'error': f'{label} connection failed: {err}'})

    def _missing_driver(self, engine: str, lib: str) -> Dict[str, Any]:
        """Result when the driver is not installed.

        Args:
            engine: Result name prefix.
            lib: Driver package name.

        Returns:
            Result dict with status 'error'.
        """
        return self.create_result(name=f'{engine}_health', value=0, status='error',
                                  details={'error': f'{lib} library not installed'})

    @staticmethod
    def _tls_context(config: Dict) -> ssl.SSLContext:
        """TLS context for a database connection from the monitor config.

        Args:
            config: Monitor config (tls_trust_server_certificate, tls_ca_file).

        Returns:
            Context that verifies the server against the CA bundle, or accepts any certificate
            when tls_trust_server_certificate is set.
        """
        if config.get('tls_trust_server_certificate'):
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            return ctx
        return ssl.create_default_context(cafile=DatabaseMonitor._ca_file(config))

    @staticmethod
    def _ca_file(config: Dict) -> Optional[str]:
        """CA bundle for verifying the server: the configured file, else certifi's bundle.

        Args:
            config: Monitor config.

        Returns:
            Path, or None to use the system store.
        """
        if config.get('tls_ca_file'):
            return config['tls_ca_file']
        try:
            import certifi
            return certifi.where()
        except ImportError:
            return None

    def _check_redis(self, config: Dict) -> Dict[str, Any]:
        """Check Redis: connect, AUTH (ACL user optional), PING; INFO when allowed."""
        try:
            import redis
        except ImportError:
            return self._missing_driver('redis', 'redis')
        timeout = float(config.get('timeout_seconds', 10))
        kw = dict(host=config.get('host') or 'localhost', port=int(config.get('port') or 6379),
                  db=int(config.get('db_index') or 0), username=config.get('user') or None,
                  password=config.get('password') or None,
                  socket_connect_timeout=timeout, socket_timeout=timeout)
        if config.get('tls'):
            trust = bool(config.get('tls_trust_server_certificate'))
            kw.update(ssl=True, ssl_cert_reqs='none' if trust else 'required',
                      ssl_check_hostname=not trust, ssl_ca_certs=None if trust else self._ca_file(config))
        start = time.time()
        try:
            client = redis.Redis(**kw)
            client.ping()
            connection_time_ms = (time.time() - start) * 1000
            details = {}
            try:
                info = client.info()
                details = {'version': info.get('redis_version'),
                           'connected_clients': info.get('connected_clients'),
                           'used_memory_mb': round((info.get('used_memory') or 0) / 1048576, 1),
                           'role': info.get('role')}
                if info.get('role') == 'slave':
                    details['master_link_status'] = info.get('master_link_status')
            except redis.exceptions.ResponseError:
                details = {'stats': 'not permitted for this user (INFO)'}
            client.close()
        except (redis.exceptions.RedisError, OSError) as e:
            return self._failed('redis', 'Redis', e)
        return self._finish('redis', 'Redis', connection_time_ms, details)

    def _check_oracle(self, config: Dict) -> Dict[str, Any]:
        """Check Oracle (thin mode, no Oracle client needed): connect by service name,
        SELECT 1 FROM dual; session count when the account may read v$session."""
        try:
            import oracledb
        except ImportError:
            return self._missing_driver('oracle', 'oracledb')
        user, password = config.get('user'), config.get('password')
        service = config.get('database')
        if not user or not password:
            return self._failed('oracle', 'Oracle', 'missing user or password in config')
        if not service:
            return self._failed('oracle', 'Oracle', 'missing service name in config')
        kw = dict(user=user, password=password, host=config.get('host') or 'localhost',
                  port=int(config.get('port') or 1521), service_name=service,
                  tcp_connect_timeout=float(config.get('timeout_seconds', 10)))
        if config.get('tls'):
            kw.update(protocol='tcps', ssl_context=self._tls_context(config),
                      ssl_server_dn_match=not config.get('tls_trust_server_certificate'))
        start = time.time()
        try:
            conn = oracledb.connect(**kw)
            connection_time_ms = (time.time() - start) * 1000
            cur = conn.cursor()
            cur.execute("SELECT 1 FROM dual")
            cur.fetchone()
            details = {'version': conn.version}
            try:
                cur.execute("SELECT COUNT(*) FROM v$session WHERE type = 'USER'")
                details['user_sessions'] = int(cur.fetchone()[0])
            except oracledb.DatabaseError:
                details['stats'] = 'not permitted for this user (v$session)'
            cur.close()
            conn.close()
        except (oracledb.Error, OSError) as e:
            return self._failed('oracle', 'Oracle', e)
        return self._finish('oracle', 'Oracle', connection_time_ms, details)

    def _check_mssql(self, config: Dict) -> Dict[str, Any]:
        """Check SQL Server (SQL login; pure-Python driver): connect, SELECT 1; user session
        count when the login has VIEW SERVER STATE."""
        try:
            import pytds
        except ImportError:
            return self._missing_driver('mssql', 'python-tds')
        user, password = config.get('user'), config.get('password')
        if not user or not password:
            return self._failed('mssql', 'SQL Server', 'missing user or password in config')
        host = config.get('host') or 'localhost'
        instance = (config.get('instance') or '').strip()
        timeout = float(config.get('timeout_seconds', 10))
        kw = dict(user=user, password=password, database=config.get('database') or None,
                  login_timeout=timeout, timeout=timeout, appname='axara-agent')
        if instance:
            kw['dsn'] = f"{host}\\{instance}"       # port found through SQL Browser
        else:
            kw.update(dsn=host, port=int(config.get('port') or 1433))
        if config.get('tls'):
            kw.update(self._mssql_tls(config))
        start = time.time()
        try:
            conn = self._mssql_connect(pytds, kw, bool(config.get('tls')) and
                                       bool(config.get('tls_trust_server_certificate')))
            connection_time_ms = (time.time() - start) * 1000
            cur = conn.cursor()
            cur.execute("SELECT 1")
            cur.fetchone()
            cur.execute("SELECT CAST(SERVERPROPERTY('ProductVersion') AS NVARCHAR(64)), "
                        "HAS_PERMS_BY_NAME(NULL, NULL, 'VIEW SERVER STATE')")
            version, can_view = cur.fetchone()
            details = {'version': version}
            if can_view:
                cur.execute("SELECT COUNT(*) FROM sys.dm_exec_sessions WHERE is_user_process = 1")
                details['user_sessions'] = int(cur.fetchone()[0])
            else:
                details['stats'] = 'not permitted for this login (VIEW SERVER STATE)'
            cur.close()
            conn.close()
        except (pytds.Error, OSError, ValueError) as e:
            return self._failed('mssql', 'SQL Server', e)
        return self._finish('mssql', 'SQL Server', connection_time_ms, details)

    @staticmethod
    def _mssql_tls(config: Dict) -> Dict[str, Any]:
        """python-tds options for an encrypted SQL Server connection (it enables TLS when a CA
        file is given and verifies the server against it).

        Args:
            config: Monitor config.

        Returns:
            Extra pytds.connect keyword arguments.
        """
        from OpenSSL import SSL as _pyopenssl   # python-tds needs pyOpenSSL for TLS
        assert _pyopenssl
        trust = bool(config.get('tls_trust_server_certificate'))
        return {'cafile': DatabaseMonitor._ca_file(config) or 'system', 'validate_host': not trust}

    @staticmethod
    def _mssql_connect(pytds, kw: Dict, trust: bool):
        """Connect to SQL Server. To trust any certificate, python-tds's context factory is
        swapped for one that does not verify, only for this connection attempt and under a
        lock, so a concurrent verified check is never affected.

        Args:
            pytds: The python-tds module.
            kw: pytds.connect keyword arguments.
            trust: Accept the server certificate without checking it.

        Returns:
            Connection.
        """
        if not trust or 'cafile' not in kw:
            return pytds.connect(**kw)
        import OpenSSL
        import pytds.tls as tds_tls

        def no_verify(_cafile):
            """TLS context that accepts the server's certificate without checking it."""
            ctx = OpenSSL.SSL.Context(OpenSSL.SSL.TLS_METHOD)
            ctx.set_verify(OpenSSL.SSL.VERIFY_NONE, lambda *a: True)
            return ctx
        with _MSSQL_TLS_LOCK:
            original = tds_tls.create_context
            tds_tls.create_context = no_verify
            try:
                return pytds.connect(**kw)
            finally:
                tds_tls.create_context = original

    def _check_mongodb(self, config: Dict) -> Dict[str, Any]:
        """Check MongoDB health"""
        try:
            from pymongo import MongoClient
            from pymongo.errors import ConnectionFailure, OperationFailure
                       
            host = config.get('host', 'localhost')
            port = config.get('port', 27017)
            user = config.get('user')
            password = config.get('password')
            db_name = config.get('database', 'admin')
            timeout_seconds = config.get('timeout_seconds', 10)

            if not user or not password:
                raise ValueError("Missing user or password in config")
            
            # Measure connection time
            start_time = time.time()
            client = MongoClient(host=host,
                                 port=port,
                                 username=user,
                                 password=password,
                                 authSource=db_name,
                                 serverSelectionTimeoutMS=timeout_seconds * 1000
            )
            
            # Ping to verify connection
            client.admin.command('ping')
            connection_time_ms = (time.time() - start_time) * 1000
            
            # Get server info
            server_info = client.server_info()
            
            # Get database stats
            db_stats = client[db_name].command('dbStats')
            
            # Get connection pool info
            server_status = client.admin.command('serverStatus')
            connections = server_status.get('connections', {})
            
            # Get replication info (if replica set)
            replication_info = {}
            try:
                repl_status = client.admin.command('replSetGetStatus')
                replication_info = {
                    'is_replica_set': True,
                    'state': repl_status.get('myState'),
                    'members': len(repl_status.get('members', []))
                }
                
                # Calculate replication lag
                if repl_status.get('members'):
                    primary_optime = None
                    secondary_optime = None
                    for member in repl_status['members']:
                        if member['stateStr'] == 'PRIMARY':
                            primary_optime = member.get('optimeDate')
                        elif member['stateStr'] == 'SECONDARY':
                            secondary_optime = member.get('optimeDate')
                    
                    if primary_optime and secondary_optime:
                        lag = (primary_optime - secondary_optime).total_seconds() * 1000
                        replication_info['replication_lag_ms'] = abs(lag)
                        
            except OperationFailure:
                replication_info['is_replica_set'] = False
            
            client.close()
            
            # Evaluate thresholds
            status = 'pass'
            threshold_config = self.threshold_config
            
            if threshold_config.get('connection_time_ms'):
                conn_time_status = self.evaluate_threshold(
                    connection_time_ms,
                    threshold_config['connection_time_ms']
                )
                if conn_time_status != 'pass':
                    status = conn_time_status
            
            if replication_info.get('replication_lag_ms'):
                if threshold_config.get('replication_lag_ms'):
                    lag_status = self.evaluate_threshold(
                        replication_info['replication_lag_ms'],
                        threshold_config['replication_lag_ms']
                    )
                    if lag_status == 'fail':
                        status = 'fail'
            
            consec = self.config.get('consecutive_failures', 3)
            ct_thresh = self.threshold_config.get('connection_time_ms', {})
            failure_reason = None
            if status != 'pass':
                if ct_thresh.get('critical') and connection_time_ms >= ct_thresh['critical']:
                    failure_reason = (
                        f"MongoDB connection time {connection_time_ms:.1f}ms in {self.name} "
                        f"exceeded consecutively {consec} times critical threshold of "
                        f"{ct_thresh['critical']}ms"
                    )
                elif ct_thresh.get('warning') and connection_time_ms >= ct_thresh['warning']:
                    failure_reason = (
                        f"MongoDB connection time {connection_time_ms:.1f}ms in {self.name} "
                        f"exceeded consecutively {consec} times warning threshold of "
                        f"{ct_thresh['warning']}ms"
                    )
                lag = replication_info.get('replication_lag_ms')
                lag_thresh = self.threshold_config.get('replication_lag_ms', {})
                if lag and lag_thresh.get('critical') and lag >= lag_thresh['critical']:
                    failure_reason = (failure_reason + "; " if failure_reason else "") + (
                        f"Replication lag {lag:.0f}ms exceeded consecutively {consec} times "
                        f"critical threshold {lag_thresh['critical']}ms"
                    )

            details = {
                'connection_time_ms': connection_time_ms,
                'version': server_info.get('version'),
                'active_connections': connections.get('current'),
                'available_connections': connections.get('available'),
                'database_size_mb': db_stats.get('dataSize', 0) / (1024 ** 2),
                'collection_count': db_stats.get('collections'),
                'replication': replication_info
            }
            if failure_reason:
                details['failure_reason'] = failure_reason

            return self.create_result(
                name='mongodb_health',
                value=1,
                status=status,
                details=details
            )
            
        except (ConnectionFailure, OperationFailure) as e:
            return self.create_result(
                name='mongodb_health',
                value=0,
                status='fail',
                details={'error': f'MongoDB connection failed: {str(e)}'}
            )
        except ImportError:
            return self.create_result(
                name='mongodb_health',
                value=0,
                status='error',
                details={'error': 'pymongo library not installed'}
            )
    
    def _check_mysql(self, config: Dict) -> Dict[str, Any]:
        """Check MySQL health"""
        try:
            import pymysql
            from pymysql import OperationalError
            
            host = config.get('host', 'localhost')
            port = config.get('port', 3306)
            user = config.get('user')
            password = config.get('password')
            database = config.get('database', 'mysql')
            timeout_seconds = config.get('timeout_seconds', 10)
            
            if not user or not password:
                raise ValueError("Missing user or password in config")
            
            # Measure connection time
            start_time = time.time()
            connection = pymysql.connect(
                host=host,
                port=port,
                user=user,
                password=password,
                database=database,
                connect_timeout=timeout_seconds
            )
            connection_time_ms = (time.time() - start_time) * 1000
            
            cursor = connection.cursor()
            
            # Get version
            cursor.execute("SELECT VERSION()")
            version = cursor.fetchone()[0]
            
            # Get connection count
            cursor.execute("SHOW STATUS LIKE 'Threads_connected'")
            threads_connected = int(cursor.fetchone()[1])
            
            cursor.execute("SHOW STATUS LIKE 'Max_used_connections'")
            max_used_connections = int(cursor.fetchone()[1])
            
            # Get database size
            cursor.execute(f"""
                SELECT 
                    SUM(data_length + index_length) / (1024 * 1024) AS size_mb
                FROM information_schema.TABLES
                WHERE table_schema = '{database}'
            """)
            size_result = cursor.fetchone()
            database_size_mb = float(size_result[0]) if size_result[0] else 0
            
            # Check replication status
            replication_info = {}
            try:
                cursor.execute("SHOW SLAVE STATUS")
                slave_status = cursor.fetchone()
                if slave_status:
                    replication_info = {
                        'is_slave': True,
                        'slave_io_running': slave_status[10] == 'Yes',
                        'slave_sql_running': slave_status[11] == 'Yes',
                        'seconds_behind_master': slave_status[32]
                    }
            except:
                replication_info['is_slave'] = False
            
            cursor.close()
            connection.close()
            
            # Evaluate thresholds
            status = 'pass'
            if self.threshold_config.get('connection_time_ms'):
                status = self.evaluate_threshold(
                    connection_time_ms,
                    self.threshold_config['connection_time_ms']
                )
            
            consec = self.config.get('consecutive_failures', 3)
            ct_thresh = self.threshold_config.get('connection_time_ms', {})
            failure_reason = None
            if status != 'pass':
                if ct_thresh.get('critical') and connection_time_ms >= ct_thresh['critical']:
                    failure_reason = (
                        f"MySQL connection time {connection_time_ms:.1f}ms in {self.name} "
                        f"exceeded consecutively {consec} times critical threshold of "
                        f"{ct_thresh['critical']}ms"
                    )
                elif ct_thresh.get('warning') and connection_time_ms >= ct_thresh['warning']:
                    failure_reason = (
                        f"MySQL connection time {connection_time_ms:.1f}ms in {self.name} "
                        f"exceeded consecutively {consec} times warning threshold of "
                        f"{ct_thresh['warning']}ms"
                    )

            details = {
                'connection_time_ms': connection_time_ms,
                'version': version,
                'threads_connected': threads_connected,
                'max_used_connections': max_used_connections,
                'database_size_mb': database_size_mb,
                'replication': replication_info
            }
            if failure_reason:
                details['failure_reason'] = failure_reason

            return self.create_result(
                name='mysql_health',
                value=1,
                status=status,
                details=details
            )
            
        except OperationalError as e:
            return self.create_result(
                name='mysql_health',
                value=0,
                status='fail',
                details={'error': f'MySQL connection failed: {str(e)}'}
            )
        except ImportError:
            return self.create_result(
                name='mysql_health',
                value=0,
                status='error',
                details={'error': 'pymysql library not installed'}
            )
    
    def _check_postgres(self, config: Dict) -> Dict[str, Any]:
        """Check PostgreSQL health"""
        try:
            import psycopg2
            from psycopg2 import OperationalError
            
            host = config.get('host', 'localhost')
            port = config.get('port', 5432)
            user = config.get('user')
            password = config.get('password')
            database = config.get('database', 'postgres')
            timeout_seconds = config.get('timeout_seconds', 10)
            
            if not user or not password:
                raise ValueError("Missing user or password in config")
            
            # Measure connection time
            start_time = time.time()
            connection = psycopg2.connect(
                host=host,
                port=port,
                user=user,
                password=password,
                database=database,
                connect_timeout=timeout_seconds
            )
            connection_time_ms = (time.time() - start_time) * 1000
            
            cursor = connection.cursor()
            
            # Get version
            cursor.execute("SELECT version()")
            version = cursor.fetchone()[0]
            
            # Get connection count
            cursor.execute("""
                SELECT count(*) FROM pg_stat_activity 
                WHERE state = 'active'
            """)
            active_connections = cursor.fetchone()[0]
            
            cursor.execute("SELECT count(*) FROM pg_stat_activity")
            total_connections = cursor.fetchone()[0]
            
            # Get database size
            cursor.execute(f"""
                SELECT pg_database_size('{database}') / (1024 * 1024) AS size_mb
            """)
            database_size_mb = float(cursor.fetchone()[0])
            
            # Check replication status
            replication_info = {}
            try:
                cursor.execute("SELECT pg_is_in_recovery()")
                is_replica = cursor.fetchone()[0]
                replication_info['is_replica'] = is_replica
                
                if is_replica:
                    cursor.execute("""
                        SELECT 
                            EXTRACT(EPOCH FROM (now() - pg_last_xact_replay_timestamp())) * 1000 
                        AS replication_lag_ms
                    """)
                    result = cursor.fetchone()
                    replication_info['replication_lag_ms'] = float(result[0]) if result[0] else 0
            except:
                replication_info['is_replica'] = False
            
            cursor.close()
            connection.close()
            
            # Evaluate thresholds
            status = 'pass'
            if self.threshold_config.get('connection_time_ms'):
                status = self.evaluate_threshold(
                    connection_time_ms,
                    self.threshold_config['connection_time_ms']
                )
            
            consec = self.config.get('consecutive_failures', 3)
            ct_thresh = self.threshold_config.get('connection_time_ms', {})
            failure_reason = None
            if status != 'pass':
                if ct_thresh.get('critical') and connection_time_ms >= ct_thresh['critical']:
                    failure_reason = (
                        f"PostgreSQL connection time {connection_time_ms:.1f}ms in {self.name} "
                        f"exceeded consecutively {consec} times critical threshold of "
                        f"{ct_thresh['critical']}ms"
                    )
                elif ct_thresh.get('warning') and connection_time_ms >= ct_thresh['warning']:
                    failure_reason = (
                        f"PostgreSQL connection time {connection_time_ms:.1f}ms in {self.name} "
                        f"exceeded consecutively {consec} times warning threshold of "
                        f"{ct_thresh['warning']}ms"
                    )
                repl_lag = replication_info.get('replication_lag_ms')
                repl_thresh = self.threshold_config.get('replication_lag_ms', {})
                if repl_lag and repl_thresh.get('critical') and repl_lag >= repl_thresh['critical']:
                    failure_reason = (failure_reason + "; " if failure_reason else "") + (
                        f"Replication lag {repl_lag:.0f}ms exceeded critical threshold "
                        f"{repl_thresh['critical']}ms"
                    )

            details = {
                'connection_time_ms': connection_time_ms,
                'version': version,
                'active_connections': active_connections,
                'total_connections': total_connections,
                'database_size_mb': database_size_mb,
                'replication': replication_info
            }
            if failure_reason:
                details['failure_reason'] = failure_reason

            return self.create_result(
                name='postgres_health',
                value=1,
                status=status,
                details=details
            )
            
        except OperationalError as e:
            return self.create_result(
                name='postgres_health',
                value=0,
                status='fail',
                details={'error': f'PostgreSQL connection failed: {str(e)}'}
            )
        except ImportError:
            return self.create_result(
                name='postgres_health',
                value=0,
                status='error',
                details={'error': 'psycopg2 library not installed'}
            )
