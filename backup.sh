#!/bin/sh
# Daily backup of the database and PDFs. Add to cron:  15 2 * * * /opt/a1sales/backup.sh
set -e
cd "$(dirname "$0")"
mkdir -p backups
STAMP=$(date +%Y-%m-%d)
docker exec a1sales python -c "import sqlite3; s=sqlite3.connect('/data/a1sales.db'); d=sqlite3.connect('/data/backup.db'); s.backup(d); d.close()"
tar czf "backups/a1sales-$STAMP.tgz" -C data backup.db pdfs
rm -f data/backup.db
find backups -name 'a1sales-*.tgz' -mtime +30 -delete
echo "Backup written: backups/a1sales-$STAMP.tgz"
