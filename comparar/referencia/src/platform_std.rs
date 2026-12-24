//! `std::thread::available_parallelism` de Rust 1.100.1 (`library/std/src/sys/thread/unix.rs`, MIT/Apache-2.0),
//! copiado para darle archivos de mentira. Cambios: `File` y `exists` miran una lista, los bloques `try` son cierres
//! y el bucle de v1 sale cuando no puede subir más (la biblioteca da vueltas sin fin).
#![allow(dead_code)]
use std::cell::RefCell;
use std::io::{self, BufReader, Cursor, Read};
use std::path::{Component, Path, PathBuf};

thread_local! {
    /// (ruta normalizada, clase: 0 archivo, 1 directorio, 2 ilegible, datos)
    pub static FILES: RefCell<Vec<(String, u64, Vec<u8>)>> = const { RefCell::new(Vec::new()) };
}

pub fn normalize(path: &[u8]) -> String {
    use std::os::unix::ffi::OsStrExt;
    let mut out = Vec::new();
    for c in Path::new(std::ffi::OsStr::from_bytes(path)).components() {
        if !out.is_empty() && out.last() != Some(&b'/') {
            out.push(b'/');
        }
        match c {
            Component::RootDir => out.push(b'/'),
            other => out.extend(other.as_os_str().as_bytes()),
        }
    }
    // Las rutas que no son UTF-8 se comparan byte a byte.
    out.iter().map(|&b| char::from(b)).collect()
}

fn key(path: &Path) -> String {
    use std::os::unix::ffi::OsStrExt;
    normalize(path.as_os_str().as_bytes())
}

fn exists(path: &Path) -> io::Result<bool> {
    let name = key(path);
    if name.contains('\0') {
        return Err(io::ErrorKind::InvalidInput.into());
    }
    let prefix = if name.ends_with('/') { name.clone() } else { format!("{name}/") };
    Ok(FILES.with(|f| {
        f.borrow()
            .iter()
            .any(|(p, _, _)| *p == name || (!name.is_empty() && p.starts_with(&prefix)))
    }))
}

pub struct File(Cursor<Vec<u8>>);

impl File {
    fn open(path: impl AsRef<Path>) -> io::Result<File> {
        let name = key(path.as_ref());
        FILES.with(|f| {
            match f.borrow().iter().find(|(p, _, _)| *p == name) {
                Some((_, 0, data)) => Ok(File(Cursor::new(data.clone()))),
                _ => Err(io::ErrorKind::NotFound.into()),
            }
        })
    }

    fn open_buffered(path: impl AsRef<Path>) -> io::Result<BufReader<File>> {
        Ok(BufReader::new(File::open(path)?))
    }
}

impl Read for File {
    fn read(&mut self, buf: &mut [u8]) -> io::Result<usize> {
        self.0.read(buf)
    }
}

/// La cuenta de `available_parallelism` en Linux, con la afinidad y los núcleos en línea dados, y lo que hace Teseo si
/// falla (`unwrap_or(1)`).
pub fn parallelism(quota: usize, affinity: Option<usize>, online: i64) -> usize {
    let quota = quota.max(1);
    if let Some(count) = affinity {
        let count = count.min(quota);
        if count != 0 {
            return count;
        }
    }
    match online {
        -1 | 0 => 1,
        cpus => (cpus as usize).min(quota),
    }
}

pub mod cgroups {
    use super::{File, exists};
    use std::borrow::Cow;
    use std::ffi::OsString;
    use std::io::{BufRead, Read};
    use std::os::unix::ffi::OsStringExt;
    use std::path::{Path, PathBuf};
    use std::str::from_utf8;

    #[derive(PartialEq)]
    enum Cgroup {
        V1,
        V2,
    }

    /// Returns cgroup CPU quota in core-equivalents, rounded down or usize::MAX if the quota cannot
    /// be determined or is not set.
    pub fn quota() -> usize {
        let mut quota = usize::MAX;
        let _: Option<()> = (|| {
            let mut buf = Vec::with_capacity(128);
            // find our place in the cgroup hierarchy
            File::open("/proc/self/cgroup").ok()?.read_to_end(&mut buf).ok()?;
            let (cgroup_path, version) =
                buf.split(|&c| c == b'\n').fold(None, |previous, line| {
                    let mut fields = line.splitn(3, |&c| c == b':');
                    // 2nd field is a list of controllers for v1 or empty for v2
                    let version = match fields.nth(1) {
                        Some(b"") => Cgroup::V2,
                        Some(controllers)
                            if from_utf8(controllers)
                                .is_ok_and(|c| c.split(',').any(|c| c == "cpu")) =>
                        {
                            Cgroup::V1
                        }
                        _ => return previous,
                    };

                    // already-found v1 trumps v2 since it explicitly specifies its controllers
                    if previous.is_some() && version == Cgroup::V2 {
                        return previous;
                    }

                    let path = fields.last()?;
                    // skip leading slash
                    Some((path[1..].to_owned(), version))
                })?;
            let cgroup_path = PathBuf::from(OsString::from_vec(cgroup_path));

            quota = match version {
                Cgroup::V1 => quota_v1(cgroup_path),
                Cgroup::V2 => quota_v2(cgroup_path),
            };
            Some(())
        })();

        quota
    }

    fn quota_v2(group_path: PathBuf) -> usize {
        let mut quota = usize::MAX;

        let mut path = PathBuf::with_capacity(128);
        let mut read_buf = String::with_capacity(20);

        // standard mount location defined in file-hierarchy(7) manpage
        let cgroup_mount = "/sys/fs/cgroup";

        path.push(cgroup_mount);
        path.push(&group_path);

        path.push("cgroup.controllers");

        // skip if we're not looking at cgroup2
        if matches!(exists(&path), Err(_) | Ok(false)) {
            return usize::MAX;
        };

        path.pop();

        let _: Option<()> = (|| {
            while path.starts_with(cgroup_mount) {
                path.push("cpu.max");

                read_buf.clear();

                if File::open(&path).and_then(|mut f| f.read_to_string(&mut read_buf)).is_ok() {
                    let raw_quota = read_buf.lines().next()?;
                    let mut raw_quota = raw_quota.split(' ');
                    let limit = raw_quota.next()?;
                    let period = raw_quota.next()?;
                    match (limit.parse::<usize>(), period.parse::<usize>()) {
                        (Ok(limit), Ok(period)) if period > 0 => {
                            quota = quota.min(limit / period);
                        }
                        _ => {}
                    }
                }

                path.pop(); // pop filename
                path.pop(); // pop dir
            }
            Some(())
        })();

        quota
    }

    fn quota_v1(group_path: PathBuf) -> usize {
        let mut quota = usize::MAX;
        let mut path = PathBuf::with_capacity(128);
        let mut read_buf = String::with_capacity(20);

        // Hardcode commonly used locations mentioned in the cgroups(7) manpage
        // if that doesn't work scan mountinfo and adjust `group_path` for bind-mounts
        let mounts: &[fn(&Path) -> Option<(_, &Path)>] = &[
            |p| Some((Cow::Borrowed("/sys/fs/cgroup/cpu"), p)),
            |p| Some((Cow::Borrowed("/sys/fs/cgroup/cpu,cpuacct"), p)),
            // this can be expensive on systems with tons of mountpoints
            // but we only get to this point when /proc/self/cgroups explicitly indicated
            // this process belongs to a cpu-controller cgroup v1 and the defaults didn't work
            find_mountpoint,
        ];

        for mount in mounts {
            let Some((mount, group_path)) = mount(&group_path) else { continue };

            path.clear();
            path.push(mount.as_ref());
            path.push(&group_path);

            // skip if we guessed the mount incorrectly
            if matches!(exists(&path), Err(_) | Ok(false)) {
                continue;
            }

            while path.starts_with(mount.as_ref()) {
                let mut parse_file = |name| {
                    path.push(name);
                    read_buf.clear();

                    let f = File::open(&path);
                    path.pop(); // restore buffer before any early returns
                    f.ok()?.read_to_string(&mut read_buf).ok()?;
                    let parsed = read_buf.trim().parse::<usize>().ok()?;

                    Some(parsed)
                };

                let limit = parse_file("cpu.cfs_quota_us");
                let period = parse_file("cpu.cfs_period_us");

                match (limit, period) {
                    (Some(limit), Some(period)) if period > 0 => quota = quota.min(limit / period),
                    _ => {}
                }

                if !path.pop() {
                    break;
                }
            }

            // we passed the try_exists above so we should have traversed the correct hierarchy
            // when reaching this line
            break;
        }

        quota
    }

    /// Scan mountinfo for cgroup v1 mountpoint with a cpu controller
    ///
    /// If the cgroupfs is a bind mount then `group_path` is adjusted to skip
    /// over the already-included prefix
    fn find_mountpoint(group_path: &Path) -> Option<(Cow<'static, str>, &Path)> {
        let mut reader = File::open_buffered("/proc/self/mountinfo").ok()?;
        let mut line = String::with_capacity(256);
        loop {
            line.clear();
            if reader.read_line(&mut line).ok()? == 0 {
                break;
            }

            let line = line.trim();
            let mut items = line.split(' ');

            let sub_path = items.nth(3)?;
            let mount_point = items.next()?;
            let mount_opts = items.next_back()?;
            let filesystem_type = items.nth_back(1)?;

            if filesystem_type != "cgroup" || !mount_opts.split(',').any(|opt| opt == "cpu") {
                // not a cgroup / not a cpu-controller
                continue;
            }

            let sub_path = Path::new(sub_path).strip_prefix("/").ok()?;

            if !group_path.starts_with(sub_path) {
                // this is a bind-mount and the bound subdirectory
                // does not contain the cgroup this process belongs to
                continue;
            }

            let trimmed_group_path = group_path.strip_prefix(sub_path).ok()?;

            return Some((Cow::Owned(mount_point.to_owned()), trimmed_group_path));
        }

        None
    }
}
