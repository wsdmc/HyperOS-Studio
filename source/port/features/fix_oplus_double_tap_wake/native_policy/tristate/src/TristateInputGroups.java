package com.android.internal.tristate;

import java.io.BufferedReader;
import java.io.IOException;
import java.io.StringReader;
import java.lang.reflect.Field;
import java.lang.reflect.Method;
import java.lang.reflect.Modifier;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.Map;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** Resolves native input group members when their logical device name changes. */
public final class TristateInputGroups {
    public static final int MAX_DUMP_CHARS = 2 * 1024 * 1024;
    private static final Pattern READER_SECTION = Pattern.compile(
        "Input Reader State(?: \\(Nums of device: [0-9]+\\))?:");
    private static final Pattern HUB_DEVICE = Pattern.compile("    (-?[0-9]+): (.+)");
    private static final Pattern READER_DEVICE = Pattern.compile("  Device (-?[0-9]+): (.+)");
    private static final Pattern MEMBERS = Pattern.compile("    EventHub Devices: \\[([^\\]]*)\\] *");
    private static final Pattern ID = Pattern.compile("-?[0-9]+");

    private TristateInputGroups() {}

    /** Call on the worker at startup or an input-device notification, never per key. */
    public static Set<Integer> discover(String configured) throws ReflectiveOperationException {
        Class<?> localServices = Class.forName("com.android.server.LocalServices");
        Class<?> internalType = Class.forName("com.android.server.input.InputManagerInternal");
        Class<?> serviceType = Class.forName("com.android.server.input.InputManagerService");
        Class<?> nativeType = Class.forName("com.android.server.input.NativeInputManagerService");
        Object local = localServices.getMethod("getService", Class.class).invoke(null, internalType);
        if (local == null) throw new ReflectiveOperationException("InputManagerInternal unavailable");
        Object service = fieldByType(local, serviceType);
        Object nativeService = fieldByType(service, nativeType);
        Method dump = nativeType.getMethod("dump");
        dump.setAccessible(true);
        Object value = dump.invoke(nativeService);
        if (!(value instanceof String)) throw new ReflectiveOperationException("Native input dump unavailable");
        return parse((String) value, configured);
    }

    private static Object fieldByType(Object owner, Class<?> wanted) throws ReflectiveOperationException {
        Field match = null;
        for (Class<?> type = owner.getClass(); type != null; type = type.getSuperclass()) {
            for (Field field : type.getDeclaredFields()) {
                if (Modifier.isStatic(field.getModifiers()) || !wanted.isAssignableFrom(field.getType())) continue;
                if (match != null) throw new ReflectiveOperationException("Ambiguous input field: " + wanted.getName());
                match = field;
            }
        }
        if (match == null) throw new NoSuchFieldException("Input field type: " + wanted.getName());
        match.setAccessible(true);
        Object value = match.get(owner);
        if (value == null) throw new ReflectiveOperationException("Null input field: " + wanted.getName());
        return value;
    }

    /** Returns only logical IDs whose native member list contains the named hardware. */
    public static Set<Integer> parse(String dump, String configured) {
        if (dump == null || dump.length() > MAX_DUMP_CHARS)
            throw new IllegalArgumentException("Native input dump missing or too large");
        if (configured == null || configured.isEmpty() || hasControl(configured))
            throw new IllegalArgumentException("Invalid slider input name");
        Map<Integer, String> hardware = new LinkedHashMap<>();
        Map<Integer, Set<Integer>> groups = new LinkedHashMap<>();
        boolean hubSeen = false, readerSeen = false, devicesSeen = false;
        boolean inHub = false, inReader = false, inDevices = false;
        Integer logical = null;
        try (BufferedReader lines = new BufferedReader(new StringReader(dump))) {
            for (String line; (line = lines.readLine()) != null;) {
                if (line.equals("Event Hub State:")) {
                    if (hubSeen || readerSeen) throw malformed("duplicate or misplaced Event Hub section");
                    hubSeen = true;
                    inHub = true;
                    continue;
                }
                if (READER_SECTION.matcher(line).matches()) {
                    if (!hubSeen || !devicesSeen || readerSeen) throw malformed("missing or duplicate input sections");
                    readerSeen = true;
                    inHub = false;
                    inDevices = false;
                    inReader = true;
                    continue;
                }
                if (!line.isEmpty() && !Character.isWhitespace(line.charAt(0))) {
                    if (inReader) requireMembers(logical, groups);
                    inHub = false;
                    inDevices = false;
                    inReader = false;
                    continue;
                }
                if (inHub) {
                    if (line.equals("  Devices:")) {
                        if (devicesSeen) throw malformed("duplicate Event Hub device list");
                        devicesSeen = true;
                        inDevices = true;
                        continue;
                    }
                    if (line.startsWith("  ") && line.length() > 2 && line.charAt(2) != ' ')
                        inDevices = false;
                    if (!inDevices) continue;
                    Matcher device = HUB_DEVICE.matcher(line);
                    if (device.matches()) {
                        int id = number(device.group(1));
                        String name = device.group(2);
                        if (hasControl(name) || hardware.put(id, name) != null)
                            throw malformed("invalid or duplicate Event Hub device");
                    }
                    continue;
                }
                if (!inReader) continue;
                Matcher device = READER_DEVICE.matcher(line);
                if (device.matches()) {
                    requireMembers(logical, groups);
                    logical = number(device.group(1));
                    if (hasControl(device.group(2)) || groups.containsKey(logical))
                        throw malformed("invalid or duplicate logical device");
                    groups.put(logical, null);
                    continue;
                }
                if (line.startsWith("  Device ")) throw malformed("invalid logical device header");
                Matcher members = MEMBERS.matcher(line);
                if (members.matches()) {
                    if (logical == null || groups.get(logical) != null)
                        throw malformed("misplaced or duplicate member list");
                    Set<Integer> ids = new LinkedHashSet<>();
                    String text = members.group(1).trim();
                    if (text.isEmpty()) throw malformed("empty member list");
                    for (String token : text.split("\\s+")) {
                        if (!ID.matcher(token).matches() || !ids.add(number(token)))
                            throw malformed("invalid or duplicate group member");
                    }
                    groups.put(logical, ids);
                } else if (line.startsWith("    EventHub Devices:")) {
                    throw malformed("invalid member list");
                }
            }
        } catch (IOException impossible) {
            throw new IllegalArgumentException("Cannot read native input dump", impossible);
        }
        if (!hubSeen || !readerSeen || !devicesSeen) throw malformed("missing input sections");
        requireMembers(logical, groups);
        Set<Integer> result = new LinkedHashSet<>();
        for (Map.Entry<Integer, Set<Integer>> group : groups.entrySet()) {
            for (Integer member : group.getValue()) {
                if (!hardware.containsKey(member)) throw malformed("unknown Event Hub member");
                if (group.getKey() >= 0 && TristateInput.matchesName(hardware.get(member), configured))
                    result.add(group.getKey());
            }
        }
        return Collections.unmodifiableSet(result);
    }

    private static void requireMembers(Integer logical, Map<Integer, Set<Integer>> groups) {
        if (logical != null && groups.get(logical) == null) throw malformed("logical device has no member list");
    }

    private static int number(String value) {
        try { return Integer.parseInt(value); }
        catch (NumberFormatException error) { throw malformed("input ID outside integer range"); }
    }

    private static boolean hasControl(String value) {
        for (int i = 0; i < value.length(); i++) if (Character.isISOControl(value.charAt(i))) return true;
        return false;
    }

    private static IllegalArgumentException malformed(String detail) {
        return new IllegalArgumentException("Malformed native input dump: " + detail);
    }
}
