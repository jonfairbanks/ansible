#!/bin/sh
set -eu

minimum=$1
case "$minimum" in
    ''|*[!0-9]*) exit 2 ;;
esac

# Check every policy before writing to any of them.
for policy in /sys/devices/system/cpu/cpufreq/policy*; do
    if ! grep -qw "$minimum" "$policy/scaling_available_frequencies" ||
        [ "$minimum" -gt "$(cat "$policy/scaling_max_freq")" ]; then
        echo "Unsupported minimum of $minimum kHz for $policy" >&2
        exit 1
    fi
done

for policy in /sys/devices/system/cpu/cpufreq/policy*; do
    file="$policy/scaling_min_freq"
    if [ "$(cat "$file")" != "$minimum" ]; then
        if [ "${2:-}" = "--check" ]; then
            echo "$file"
        else
            echo "$minimum" > "$file"
        fi
    fi
done
