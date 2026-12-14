//! Fake HTTP server: scripted answers per path, records every request.
#![allow(dead_code)]
use serde_json::Value;
use std::collections::HashMap;
use std::io::{BufRead, BufReader, Read, Write};
use std::net::TcpListener;
use std::sync::{Arc, Mutex};

pub type Handler = Box<dyn FnMut(&Value) -> (u16, String) + Send>;

#[derive(Clone, Debug)]
pub struct Req {
    pub method: String,
    pub path: String,
    pub body: Value,
}

pub struct Mock {
    pub url: String,
    routes: Arc<Mutex<HashMap<String, Handler>>>,
    log: Arc<Mutex<Vec<Req>>>,
}

impl Mock {
    pub fn start() -> Mock {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let url = format!("http://{}", listener.local_addr().unwrap());
        let routes: Arc<Mutex<HashMap<String, Handler>>> = Default::default();
        let log: Arc<Mutex<Vec<Req>>> = Default::default();
        let (r, l) = (routes.clone(), log.clone());
        std::thread::spawn(move || {
            for stream in listener.incoming().flatten() {
                let (r, l) = (r.clone(), l.clone());
                std::thread::spawn(move || serve(stream, r, l));
            }
        });
        Mock { url, routes, log }
    }
    /// Constant 200 answer.
    pub fn route(&self, path: &str, body: Value) -> &Self {
        let s = body.to_string();
        self.route_fn(path, move |_| (200, s.clone()))
    }
    /// Answers in order; the last one repeats.
    pub fn seq(&self, path: &str, bodies: Vec<Value>) -> &Self {
        let mut i = 0;
        self.route_fn(path, move |_| {
            let b = bodies[i.min(bodies.len() - 1)].to_string();
            i += 1;
            (200, b)
        })
    }
    pub fn route_fn(&self, path: &str, f: impl FnMut(&Value) -> (u16, String) + Send + 'static) -> &Self {
        self.routes.lock().unwrap().insert(path.into(), Box::new(f));
        self
    }
    pub fn requests(&self) -> Vec<Req> {
        self.log.lock().unwrap().clone()
    }
    pub fn count(&self, path: &str) -> usize {
        self.requests().iter().filter(|r| r.path == path).count()
    }
}

fn serve(stream: std::net::TcpStream, routes: Arc<Mutex<HashMap<String, Handler>>>, log: Arc<Mutex<Vec<Req>>>) {
    let mut rd = BufReader::new(stream.try_clone().unwrap());
    let mut w = stream;
    loop {
        let mut line = String::new();
        if rd.read_line(&mut line).unwrap_or(0) == 0 {
            return;
        }
        let mut it = line.split_whitespace();
        let (method, path) = (it.next().unwrap_or("").to_string(), it.next().unwrap_or("").to_string());
        let mut len = 0usize;
        loop {
            let mut h = String::new();
            rd.read_line(&mut h).unwrap();
            if h.trim().is_empty() {
                break;
            }
            if let Some((k, v)) = h.split_once(':') {
                if k.eq_ignore_ascii_case("content-length") {
                    len = v.trim().parse().unwrap_or(0);
                }
            }
        }
        let mut buf = vec![0u8; len];
        rd.read_exact(&mut buf).unwrap();
        let body: Value = serde_json::from_slice(&buf).unwrap_or(Value::Null);
        log.lock().unwrap().push(Req { method, path: path.clone(), body: body.clone() });
        let (code, out) = match routes.lock().unwrap().get_mut(&path) {
            Some(f) => f(&body),
            None => (404, "{}".into()),
        };
        // A 3xx answer carries its body as the Location target.
        let resp = if (300..400).contains(&code) {
            format!("HTTP/1.1 {code} X\r\nLocation: {out}\r\nContent-Length: 0\r\n\r\n")
        } else {
            format!("HTTP/1.1 {code} X\r\nContent-Type: application/json\r\nContent-Length: {}\r\n\r\n{out}", out.len())
        };
        if w.write_all(resp.as_bytes()).is_err() {
            return;
        }
    }
}
