"""
movulift.io.tagio: read and write tag values in blocking calls with explicit timeouts; folder browse; globals access
(shared stores); dataset construction.

Target: Ignition 8.3 (bench 8.3.11), gateway scope, Jython 2.7. Project Movu, tag provider default.
Design: DS-IGN-03 section 2 (io.tagio), D4 (getGlobals only for the run generation, the lease and HTTP clients);
Set B reference/ignition-facts.md 2.6 (readBlocking returns QualifiedValue, writeBlocking returns QualityCode, both
default 45000 ms timeout) and 2.4 (getGlobals persists for the JVM lifetime) (pin 6bf2802).
Used by: movulift.runtime.* (the only path from runtime code to tags).
Tags read/written: whatever paths the caller passes (paths are spelled only in movulift.runtime.paths).
"""

# Explicit timeouts (Set B worker step 5: "with an explicit timeout"). Starting values, not requirements: far below the
# 45000 ms default so a stuck tag system ends a timer run instead of holding it. ARCHITECT-REVIEW: tune on the bench.
READ_TIMEOUT_MS = 5000
WRITE_TIMEOUT_MS = 5000


def read_values(paths):
    """
    Read many tags in one system.tag.readBlocking call.

    Args:
        paths (list of str): full tag paths ("[default]Movu/...").

    Returns:
        list of (value, is_good) tuples, one per path, in order. On a failed call every entry is (None, False).

    Side effects: one readBlocking call; one error line on the `Movu` logger if the call itself fails.
    Tags written: none.
    Errors: none raised (a failed read is reported as bad quality so the caller's rules decide).
    Design: fact base 2.6 readBlocking; Set B worker step 5 (one read with an explicit timeout).
    """
    path_list = list(paths)
    if not path_list:
        return []
    try:
        qualified_values = system.tag.readBlocking(path_list, READ_TIMEOUT_MS)
    except movulift.io.log.boundary_errors() as error:
        movulift.io.log.log("error", "readBlocking of {0} paths failed ({1}); first path {2}".format(
            len(path_list), movulift.io.log.describe_error(error)[1], path_list[0]))
        return [(None, False) for _path in path_list]
    results = []
    for qualified_value in qualified_values:
        results.append((qualified_value.value, bool(qualified_value.quality.isGood())))
    return results


def write_values(path_value_pairs):
    """
    Write many tags in one system.tag.writeBlocking call.

    Args:
        path_value_pairs (list of (str, object)): full tag path and value, in the order to write.

    Returns:
        list of bool, one per pair: True when the write returned a Good quality code.

    Side effects: one writeBlocking call; one warn line on the `Movu` logger naming every path that was not Good.
    Tags written: the given paths.
    Errors: none raised (a failed call returns all False and logs).
    Design: fact base 2.6 writeBlocking; Set B worker step 3 (one write per group, explicit timeout). Whether one
    multi-path writeBlocking lands as one unit is not in the fact base.
    """
    pair_list = list(path_value_pairs)
    if not pair_list:
        return []
    path_list = [pair[0] for pair in pair_list]
    value_list = [pair[1] for pair in pair_list]
    try:
        quality_codes = system.tag.writeBlocking(path_list, value_list, WRITE_TIMEOUT_MS)
    except movulift.io.log.boundary_errors() as error:
        movulift.io.log.log("error", "writeBlocking of {0} paths failed ({1}); first path {2}".format(
            len(path_list), movulift.io.log.describe_error(error)[1], path_list[0]))
        return [False for _path in path_list]
    write_ok = [bool(quality_code.isGood()) for quality_code in quality_codes]
    failed_paths = [path_list[index] + "=" + str(quality_codes[index])
                    for index in range(len(write_ok)) if not write_ok[index]]
    if failed_paths:
        movulift.io.log.log("warn", "tag write not Good: " + ", ".join(failed_paths[:10]))
    return write_ok


def read_folder(root, members):
    """
    Read named members below one folder or UDT instance in one call.

    Args:
        root (str): folder path without a trailing slash, e.g. "[default]Movu/Channel/Main/State".
        members (list of str): member names, may contain "/" for nested members ("MOV/Fault").

    Returns:
        tuple (values_by_member, bad_members): dict member -> value (None when the quality is not Good), and the list
        of members whose quality was not Good.

    Side effects: one readBlocking call (through read_values).  Tags written: none.
    Errors: none raised.
    Design: DS-IGN-03 section 2 (read_folder helper).
    """
    member_list = list(members)
    results = read_values([root + "/" + member for member in member_list])
    values_by_member = {}
    bad_members = []
    for member, (value, is_good) in zip(member_list, results):
        values_by_member[member] = value if is_good else None
        if not is_good:
            bad_members.append(member)
    return (values_by_member, bad_members)


def browse_names(folder_path):
    """
    List the names of the direct children (tags, folders or UDT instances) of a folder, sorted.

    Args:
        folder_path (str): full folder path, e.g. "[default]Movu/Channel/Main/Requests".

    Returns:
        list of str: child names, sorted; empty when the folder is missing or the browse fails.

    Side effects: one system.tag.browse call; an error line on the `Movu` logger when it fails.  Tags written: none.
    Errors: none raised.
    Design: ARCHITECT-REVIEW: system.tag.browse is not in the Set B fact base (an Ignition function since 8.0; result
    rows read through getResults() and the "name" key). Added beyond DS-IGN-03 section 2 so the worker can find the
    request records of its channel and the channel order without a second list in configuration. Prove on the bench.
    """
    try:
        browse_results = system.tag.browse(folder_path)
        rows = browse_results.getResults()
    except movulift.io.log.boundary_errors() as error:
        movulift.io.log.log("error", "browse of {0} failed ({1})".format(
            folder_path, movulift.io.log.describe_error(error)[1]))
        return []
    child_names = []
    for row in rows:
        child_names.append(str(row["name"]))
    return sorted(child_names)


def get_globals():
    """
    Return the gateway globals dictionary (lives for the JVM lifetime, survives project restarts).

    Args: none.

    Returns:
        dict-like: system.util.getGlobals().

    Side effects: none.  Tags written: none.
    Errors: none expected.
    Design: DS-IGN-03 D4 (globals hold only the run generation, the stopping mark, the in-flight lease and HTTP
    clients; the key names are in movulift.runtime.paths); fact base 2.4.
    ARCHITECT-REVIEW: public accessor added beyond DS-IGN-03 section 2 (io is the only system.* user, and the design
    names no io module for globals).
    """
    return system.util.getGlobals()


def shared_store(store_key):
    """
    Return the dict that lives in the gateway globals under store_key, creating it empty the first time.

    Args:
        store_key (str): full globals key, spelled by movulift.runtime.paths.global_store_key (one key per project namespace).

    Returns:
        dict: the same object on every call until the gateway JVM restarts (outlives project saves and library reloads).

    Side effects: creates the entry in the globals on first use.  Tags written: none.
    Errors: none expected.
    Design: DS-IGN-03 D4 (getGlobals for process-lifetime state); fact base 2.4 (persists for the JVM lifetime). Moved here
    from movulift.io.shared by WO_MVP_INTEGRATE (one globals helper).
    """
    globals_dict = get_globals()
    if store_key not in globals_dict:
        globals_dict[store_key] = {}
    return globals_dict[store_key]


def make_dataset(column_names, rows):
    """
    Build an Ignition Dataset from column names and a list of row lists (for a Dataset memory tag).

    Args:
        column_names (list of str): headers.
        rows (list of list): one list per row, in column order.

    Returns:
        Dataset object (what system.dataset.toDataSet returns).

    Side effects: none.  Tags written: none.
    Errors: whatever system.dataset.toDataSet raises (the caller's run guard logs it).
    Design: DS-IGN-03 section 3 (Events/Journal dataset). UNVERIFIED: system.dataset.toDataSet is not in the fact base.
    Moved here from movulift.io.shared by WO_MVP_INTEGRATE.
    """
    return system.dataset.toDataSet(column_names, rows)
