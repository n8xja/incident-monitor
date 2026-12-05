proxy_http_version 1.1;
# Keep the port in Host, or WebSockets and redirects break on ports other than 443.
proxy_set_header Host $http_host;
# The app reads the browser's address from the right-hand end of X-Forwarded-For.
proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
proxy_set_header X-Real-IP $remote_addr;
proxy_set_header X-Forwarded-Proto https;
proxy_set_header Upgrade $http_upgrade;
proxy_set_header Connection $connection_upgrade;
proxy_read_timeout 3600s;
proxy_hide_header Server;
