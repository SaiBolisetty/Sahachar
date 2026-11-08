#!/bin/sh
# A dump of the database every night. Nothing is deleted: tonight's file takes the place of
# the one from the same weekday last week, and the first dump made in a month is kept under
# the month's name. That leaves the last seven days and one file for every month.
#
# To restore one:  pg_restore -h db -U postgres -d brain --clean /backups/brain-Mon.dump
set -u

while true; do
  day="/backups/brain-$(date +%a).dump"
  month="/backups/brain-$(date +%Y-%m).dump"
  if pg_dump -h db -U postgres -Fc brain > "$day.part"; then
    mv "$day.part" "$day"
    [ -f "$month" ] || cp "$day" "$month"
    echo "$(date -Iseconds) backup written: $day"
  else
    echo "$(date -Iseconds) BACKUP FAILED" >&2
  fi
  sleep 86400
done
