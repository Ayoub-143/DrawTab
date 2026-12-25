@echo off
rem Control the Phone Tablet background service. Usage: phonetablet [status|logs|start|stop|restart|aspect W:H|selftest|phone|uninstall]
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0phonetablet.ps1" %*
