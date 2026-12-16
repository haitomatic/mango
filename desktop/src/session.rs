//! One child per project. Only the host holds the write end of its control pipe.
use std::{
    io::{BufRead, BufReader, Read, Write},
    path::{Path, PathBuf},
    process::{Child, ChildStdout, Command, Stdio},
    sync::mpsc,
    thread,
    time::{Duration, Instant},
};
use tauri::Url;

#[derive(Debug, PartialEq)]
pub enum Failure {
    Project,
    Unsupported,
    Busy,
    Service,
}

struct Process(Child);

impl Drop for Process {
    fn drop(&mut self) {
        // A normal shutdown is EOF. Only terminate our own child if it stops responding.
        drop(self.0.stdin.take());
        let deadline = Instant::now() + Duration::from_secs(2);
        while Instant::now() < deadline {
            if let Ok(Some(_)) = self.0.try_wait() {
                return;
            }
            thread::sleep(Duration::from_millis(20));
        }
        let _ = self.0.kill();
        let _ = self.0.wait();
    }
}

pub struct Session {
    _process: Process,
    pub root: Url,
    pub project: PathBuf,
    pub editing: bool,
}

// Accept only the literal loopback address and path format produced by studio.server.
fn endpoint(line: &str) -> Result<Url, Failure> {
    let raw = line.trim_end_matches(['\r', '\n']);
    match raw {
        "unavailable" => return Err(Failure::Project),
        "unsupported" => return Err(Failure::Unsupported),
        "busy" => return Err(Failure::Busy),
        _ => {}
    }
    let url = Url::parse(raw).map_err(|_| Failure::Service)?;
    let port = url
        .port()
        .filter(|&port| port > 0)
        .ok_or(Failure::Service)?;
    let token = url.path().trim_matches('/');
    if token.len() != 32
        || !token
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'_')
        || raw != format!("http://127.0.0.1:{port}/{token}/")
    {
        return Err(Failure::Service);
    }
    Ok(url)
}

pub fn allowed(root: &Url, target: &Url) -> bool {
    // Studio uses relative download links. API calls and subresources need no navigation grants.
    if root == target {
        return true;
    }
    let Some(relative) = target.as_str().strip_prefix(root.as_str()) else {
        return false;
    };
    let Some((run, file)) = relative.split_once('/') else {
        return false;
    };
    !run.is_empty()
        && run.bytes().all(|b| b.is_ascii_digit())
        && matches!(
            file,
            "manifest.json"
                | "assembly.step"
                | "costs.csv"
                | "energy.csv"
                | "connections.csv"
                | "balance.json"
                | "quantities.csv"
        )
}

pub fn download(root: &Url, target: &Url, editing: bool) -> bool {
    // Verified exports are generated in the current Studio page as object URLs.
    allowed(root, target)
        || (editing && target.scheme() == "blob" && target.origin() == root.origin())
}

impl Session {
    pub fn open(
        python: &Path,
        project: &Path,
        editing: bool,
    ) -> Result<(Self, BufReader<ChildStdout>), Failure> {
        let path = project.to_str().ok_or(Failure::Project)?;
        let request = if editing {
            serde_json::to_vec(&serde_json::json!({"mode": "edit", "project": path}))
        } else {
            serde_json::to_vec(path)
        }
        .map_err(|_| Failure::Project)?;
        if request.len() >= 65536 {
            return Err(Failure::Project);
        }
        let mut cmd = Command::new(python);
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            cmd.creation_flags(0x08000000); // CREATE_NO_WINDOW
        }
        let mut process = Process(
            cmd.args(["-I", "-B", "-m", "mango.desktop"])
                .current_dir(python.parent().ok_or(Failure::Service)?)
                .stdin(Stdio::piped())
                .stdout(Stdio::piped())
                .stderr(Stdio::null())
                .spawn()
                .map_err(|_| Failure::Service)?,
        );
        let output = process.0.stdout.take().ok_or(Failure::Service)?;
        let mut input = process.0.stdin.take().ok_or(Failure::Service)?;
        let (send, receive) = mpsc::sync_channel(1);
        // Bound both the write and the first reply, even if the interpreter stalls at startup.
        thread::spawn(move || {
            let mut output = BufReader::new(output);
            let mut line = String::new();
            if input
                .write_all(&request)
                .and_then(|_| input.write_all(b"\n"))
                .is_ok()
                && output.by_ref().take(256).read_line(&mut line).is_ok()
                && line.ends_with('\n')
            {
                let _ = send.send((input, output, endpoint(&line)));
            }
        });
        let (input, output, root) = receive
            .recv_timeout(Duration::from_secs(15))
            .map_err(|_| Failure::Service)?;
        process.0.stdin = Some(input);
        Ok((
            Session {
                _process: process,
                root: root?,
                project: project.to_owned(),
                editing,
            },
            output,
        ))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const ROOT: &str = "http://127.0.0.1:44123/abcdefghijklmnopqrstuvwxY0_1-234/";

    #[test]
    fn only_a_canonical_session_can_become_a_window() {
        assert!(endpoint(ROOT).is_ok());
        assert_eq!(endpoint("unavailable\n"), Err(Failure::Project));
        assert_eq!(endpoint("unsupported\n"), Err(Failure::Unsupported));
        assert_eq!(endpoint("busy\n"), Err(Failure::Busy));
        for invalid in [
            ROOT.replace("127.0.0.1", "localhost"),
            ROOT.replace("44123", "0"),
            ROOT.replace("127.", "name@127."),
            ROOT.replace("abc", ""),
            ROOT.replace("abc", "a/b"),
            ROOT.replace("abc", "x/../abc"),
            format!("{ROOT}#extra"),
            format!("{ROOT}?test"),
        ] {
            assert_eq!(endpoint(&invalid), Err(Failure::Service));
        }
    }

    #[test]
    fn only_editor_downloads_can_use_local_blobs() {
        let root = endpoint(ROOT).unwrap();
        let export = Url::parse("blob:http://127.0.0.1:44123/resource").unwrap();
        let other = Url::parse("blob:http://127.0.0.1:40000/resource").unwrap();
        assert!(download(&root, &export, true));
        assert!(!download(&root, &export, false));
        assert!(!download(&root, &other, true));
        assert!(!allowed(&root, &export));
    }

    #[test]
    fn navigation_stays_in_the_current_project() {
        let root = endpoint(ROOT).unwrap();
        assert!(allowed(&root, &root));
        assert!(allowed(&root, &root.join("002/assembly.step").unwrap()));
        for path in [
            "https://example.org/",
            "file:///etc/hosts",
            "http://127.0.0.1:9999/",
            "../stale/",
            "latest/summary",
            "jobs/session",
            "1/model.py",
            "1/costs.csv?x",
        ] {
            assert!(!allowed(&root, &root.join(path).unwrap()));
        }
    }
}
