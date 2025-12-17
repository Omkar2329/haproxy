#!/usr/bin/env python3
"""
HAProxy & Keepalived Configuration Manager Web API
Flask application for managing HAProxy and Keepalived configurations
"""

from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS
import paramiko
import logging
from typing import List, Dict
import os

app = Flask(__name__, static_folder='static')
CORS(app)

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


class HAProxyConfigManager:
    """Manager for HAProxy configuration"""
    
    def __init__(self, haproxy_server: str, username: str, password: str = None, key_file: str = None):
        self.haproxy_server = haproxy_server
        self.username = username
        self.password = password
        self.key_file = key_file
        self.config_path = "/etc/haproxy/conf.d/app.cfg"

    def generate_config(self,
                       app_name: str,
                       external_ip: str,
                       nodeport: int,
                       nodes: List[Dict[str, str]],
                       ssl_cert_path: str = None,
                       balance_algorithm: str = "roundrobin") -> str:
        """Generate HAProxy configuration"""
        frontend_name = f"{app_name}_frontend"
        backend_name = f"{app_name}_backend"

        config = f"\n# Configuration for {app_name}\n"
        config += f"frontend {frontend_name}\n"
        config += f"    bind {external_ip}:80\n"

        if ssl_cert_path:
            config += f"    bind {external_ip}:443 ssl crt {ssl_cert_path}\n"

        config += f"    default_backend {backend_name}\n\n"
        config += f"backend {backend_name}\n"
        config += f"    balance {balance_algorithm}\n"

        for node in nodes:
            config += f"    server {node['name']} {node['ip']}:{nodeport} check\n"

        config += "\n"
        return config

    def backup_config(self, ssh_client):
        """Create backup of current configuration"""
        backup_path = f"{self.config_path}.backup"
        command = f"sudo cp {self.config_path} {backup_path}"
        try:
            stdin, stdout, stderr = ssh_client.exec_command(command)
            return stdout.channel.recv_exit_status() == 0
        except Exception as e:
            logger.error(f"Backup error: {str(e)}")
            return False

    def append_config(self, config_block: str) -> Dict:
        """Append configuration to HAProxy"""
        try:
            ssh = paramiko.SSHClient()
            ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())

            # Connect via SSH
            if self.key_file:
                ssh.connect(
                    self.haproxy_server,
                    username=self.username,
                    key_filename=self.key_file,
                    timeout=10
                )
            else:
                ssh.connect(
                    self.haproxy_server,
                    username=self.username,
                    password=self.password,
                    timeout=10
                )

            # Create backup
            backup_status = self.backup_config(ssh)

            # Append configuration
            escaped_config = config_block.replace("'", "'\\''")
            append_command = f"echo '{escaped_config}' | sudo tee -a {self.config_path} > /dev/null"
            stdin, stdout, stderr = ssh.exec_command(append_command)

            if stdout.channel.recv_exit_status() != 0:
                error_msg = stderr.read().decode()
                ssh.close()
                return {"success": False, "message": f"Failed to append config: {error_msg}"}

            # Validate configuration
            validate_command = "sudo haproxy -c -f /etc/haproxy/haproxy.cfg"
            stdin, stdout, stderr = ssh.exec_command(validate_command)
            validation_output = stdout.read().decode() + stderr.read().decode()

            if "Configuration file is valid" not in validation_output:
                ssh.close()
                return {"success": False, "message": f"Validation failed: {validation_output}"}

            # Reload HAProxy
            reload_command = "sudo systemctl reload haproxy"
            stdin, stdout, stderr = ssh.exec_command(reload_command)

            if stdout.channel.recv_exit_status() != 0:
                error_msg = stderr.read().decode()
                ssh.close()
                return {"success": False, "message": f"Reload failed: {error_msg}"}

            # Check status
            status_command = "sudo systemctl status haproxy | grep Active"
            stdin, stdout, stderr = ssh.exec_command(status_command)
            status = stdout.read().decode().strip()

            ssh.close()
            return {
                "success": True,
                "message": "Configuration applied successfully",
                "backup_created": backup_status,
                "haproxy_status": status
            }

        except paramiko.AuthenticationException:
            return {"success": False, "message": "Authentication failed"}
        except paramiko.SSHException as e:
            return {"success": False, "message": f"SSH error: {str(e)}"}
        except Exception as e:
            return {"success": False, "message": f"Error: {str(e)}"}


class KeepalivedConfigManager:
    """Manager for Keepalived configuration"""
    
    def __init__(self, keepalived_server: str, username: str, password: str = None, key_file: str = None):
        self.keepalived_server = keepalived_server
        self.username = username
        self.password = password
        self.key_file = key_file
        self.config_path = "/etc/keepalived/keepalived.conf"

    def generate_config(self,
                       instance_name: str,
                       state: str,
                       interface: str,
                       virtual_router_id: int,
                       priority: int,
                       advert_int: int,
                       auth_password: str,
                       virtual_ip: str) -> str:
        """Generate Keepalived VRRP instance configuration"""
        config = f"\nvrrp_instance {instance_name} {{\n"
        config += f"    state {state}\n"
        config += f"    interface {interface}\n"
        config += f"    virtual_router_id {virtual_router_id}\n"
        config += f"    priority {priority}\n"
        config += f"    advert_int {advert_int}\n"
        config += f"    authentication {{\n"
        config += f"        auth_type PASS\n"
        config += f"        auth_pass {auth_password}\n"
        config += f"    }}\n"
        config += f"    virtual_ipaddress {{\n"
        config += f"        {virtual_ip}\n"
        config += f"    }}\n"
        config += f"    notify_master \"systemctl restart haproxy.service\"\n"
        config += f"    notify_backup \"systemctl stop haproxy.service\"\n"
        config += f"}}\n"
        return config

    def backup_config(self, ssh_client):
        """Create backup of current configuration"""
        backup_path = f"{self.config_path}.backup"
        command = f"sudo cp {self.config_path} {backup_path}"
        try:
            stdin, stdout, stderr = ssh_client.exec_command(command)
            return stdout.channel.recv_exit_status() == 0
        except Exception as e:
            logger.error(f"Backup error: {str(e)}")
            return False

    def append_config(self, config_block: str) -> Dict:
        """Append configuration to Keepalived"""
        try:
            ssh = paramiko.SSHClient()
            ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())

            # Connect via SSH
            if self.key_file:
                ssh.connect(
                    self.keepalived_server,
                    username=self.username,
                    key_filename=self.key_file,
                    timeout=10
                )
            else:
                ssh.connect(
                    self.keepalived_server,
                    username=self.username,
                    password=self.password,
                    timeout=10
                )

            # Create backup
            backup_status = self.backup_config(ssh)

            # Append configuration
            escaped_config = config_block.replace("'", "'\\''")
            append_command = f"echo '{escaped_config}' | sudo tee -a {self.config_path} > /dev/null"
            stdin, stdout, stderr = ssh.exec_command(append_command)

            if stdout.channel.recv_exit_status() != 0:
                error_msg = stderr.read().decode()
                ssh.close()
                return {"success": False, "message": f"Failed to append config: {error_msg}"}

            # Validate configuration (check syntax)
            validate_command = "sudo keepalived -t -f /etc/keepalived/keepalived.conf"
            stdin, stdout, stderr = ssh.exec_command(validate_command)
            validation_output = stderr.read().decode()

            # Keepalived outputs to stderr even on success
            if "error" in validation_output.lower() and "configuration is valid" not in validation_output.lower():
                ssh.close()
                return {"success": False, "message": f"Validation failed: {validation_output}"}

            # Reload Keepalived
            reload_command = "sudo systemctl reload keepalived"
            stdin, stdout, stderr = ssh.exec_command(reload_command)

            if stdout.channel.recv_exit_status() != 0:
                error_msg = stderr.read().decode()
                ssh.close()
                return {"success": False, "message": f"Reload failed: {error_msg}"}

            # Check status
            status_command = "sudo systemctl status keepalived | grep Active"
            stdin, stdout, stderr = ssh.exec_command(status_command)
            status = stdout.read().decode().strip()

            ssh.close()
            return {
                "success": True,
                "message": "Configuration applied successfully",
                "backup_created": backup_status,
                "keepalived_status": status
            }

        except paramiko.AuthenticationException:
            return {"success": False, "message": "Authentication failed"}
        except paramiko.SSHException as e:
            return {"success": False, "message": f"SSH error: {str(e)}"}
        except Exception as e:
            return {"success": False, "message": f"Error: {str(e)}"}


# Flask Routes
@app.route('/')
def index():
    """Serve the main HTML page"""
    return send_from_directory('static', 'index.html')


@app.route('/health', methods=['GET'])
def health_check():
    """Health check endpoint"""
    return jsonify({"status": "healthy"}), 200


@app.route('/api/generate-haproxy-config', methods=['POST'])
def generate_haproxy_config():
    """Generate HAProxy configuration"""
    try:
        data = request.json
        
        manager = HAProxyConfigManager(
            haproxy_server=data.get('haproxy_server'),
            username=data.get('ssh_username'),
            password=data.get('ssh_password'),
            key_file=data.get('ssh_key_file')
        )
        
        config = manager.generate_config(
            app_name=data.get('app_name'),
            external_ip=data.get('external_ip'),
            nodeport=int(data.get('nodeport')),
            nodes=data.get('nodes', []),
            ssl_cert_path=data.get('ssl_cert_path'),
            balance_algorithm=data.get('balance_algorithm', 'roundrobin')
        )
        
        return jsonify({"success": True, "config": config}), 200
        
    except Exception as e:
        logger.error(f"Error generating HAProxy config: {str(e)}")
        return jsonify({"success": False, "message": str(e)}), 500


@app.route('/api/apply-haproxy-config', methods=['POST'])
def apply_haproxy_config():
    """Apply HAProxy configuration"""
    try:
        data = request.json
        
        manager = HAProxyConfigManager(
            haproxy_server=data.get('haproxy_server'),
            username=data.get('ssh_username'),
            password=data.get('ssh_password'),
            key_file=data.get('ssh_key_file')
        )
        
        config = manager.generate_config(
            app_name=data.get('app_name'),
            external_ip=data.get('external_ip'),
            nodeport=int(data.get('nodeport')),
            nodes=data.get('nodes', []),
            ssl_cert_path=data.get('ssl_cert_path'),
            balance_algorithm=data.get('balance_algorithm', 'roundrobin')
        )
        
        result = manager.append_config(config)
        
        if result['success']:
            return jsonify(result), 200
        else:
            return jsonify(result), 500
            
    except Exception as e:
        logger.error(f"Error applying HAProxy config: {str(e)}")
        return jsonify({"success": False, "message": str(e)}), 500


@app.route('/api/generate-keepalived-config', methods=['POST'])
def generate_keepalived_config():
    """Generate Keepalived configuration"""
    try:
        data = request.json
        
        manager = KeepalivedConfigManager(
            keepalived_server=data.get('keepalived_server'),
            username=data.get('ssh_username'),
            password=data.get('ssh_password'),
            key_file=data.get('ssh_key_file')
        )
        
        config = manager.generate_config(
            instance_name=data.get('instance_name'),
            state=data.get('state'),
            interface=data.get('interface'),
            virtual_router_id=int(data.get('virtual_router_id')),
            priority=int(data.get('priority')),
            advert_int=int(data.get('advert_int', 1)),
            auth_password=data.get('auth_password'),
            virtual_ip=data.get('virtual_ip')
        )
        
        return jsonify({"success": True, "config": config}), 200
        
    except Exception as e:
        logger.error(f"Error generating Keepalived config: {str(e)}")
        return jsonify({"success": False, "message": str(e)}), 500


@app.route('/api/apply-keepalived-config', methods=['POST'])
def apply_keepalived_config():
    """Apply Keepalived configuration"""
    try:
        data = request.json
        
        manager = KeepalivedConfigManager(
            keepalived_server=data.get('keepalived_server'),
            username=data.get('ssh_username'),
            password=data.get('ssh_password'),
            key_file=data.get('ssh_key_file')
        )
        
        config = manager.generate_config(
            instance_name=data.get('instance_name'),
            state=data.get('state'),
            interface=data.get('interface'),
            virtual_router_id=int(data.get('virtual_router_id')),
            priority=int(data.get('priority')),
            advert_int=int(data.get('advert_int', 1)),
            auth_password=data.get('auth_password'),
            virtual_ip=data.get('virtual_ip')
        )
        
        result = manager.append_config(config)
        
        if result['success']:
            return jsonify(result), 200
        else:
            return jsonify(result), 500
            
    except Exception as e:
        logger.error(f"Error applying Keepalived config: {str(e)}")
        return jsonify({"success": False, "message": str(e)}), 500


if __name__ == '__main__':
    port = int(os.environ.get('PORT', 8080))
    app.run(host='0.0.0.0', port=port, debug=False)
