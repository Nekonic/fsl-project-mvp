#!/bin/sh
name=$1 user=$2
shift 2

{
  rm -rf "/tmp/$name" /etc/slot.env /var/lib/apt/lists/* /var/log/journal/*
  find /var/log -type f -exec truncate -s 0 {} +
  sed -i '/^127\.0\.1\.1[[:space:]]/d' /etc/hosts
  ldconfig
  systemd-sysusers
  journalctl --update-catalog
  touch -r /usr /etc/.updated /var/.updated
  cloud-init clean --logs
  : > /etc/machine-id
  rm -f /etc/ssh/ssh_host_* /root/.ssh/authorized_keys "/home/$user/.ssh/authorized_keys"
  rm -f /root/.*_history /home/*/.*_history
  fstrim /
} >/dev/null

check() {
  said=$1
  shift
  if "$@" >/dev/null 2>&1; then echo "ok $said"; else echo "failed $said"; fi
}

none_of() {
  for path; do [ ! -e "$path" ] || return 1; done
}

updated() {
  ! systemd-analyze condition "ConditionNeedsUpdate=$1"
}

root_700() {
  [ "$(stat -c '%U %a' "$1")" = "root 700" ]
}

check "no first-boot update of etc" updated /etc
check "no first-boot update of var" updated /var
check "the machine id is empty" [ ! -s /etc/machine-id ]
check "cloud-init's instance is cleaned" none_of /var/lib/cloud/instance
check "no ssh host key" none_of /etc/ssh/ssh_host_*
check "no key of the builder" none_of /root/.ssh/authorized_keys "/home/$user/.ssh/authorized_keys"
check "no shell history" none_of /root/.*_history /home/*/.*_history
check "no file of the build" none_of "/tmp/$name" /etc/slot.env
for judge in reset check; do
  case " $* " in
    *" $judge "*) ;;
    *) [ -e "/opt/range/$judge" ] || continue ;;
  esac
  check "the judge file $judge is root's with mode 700" root_700 "/opt/range/$judge"
done
echo checked
