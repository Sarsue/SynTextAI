package main

import (
	"net"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestEnvKeepsDefaultPortWhenFree(t *testing.T) {
	dir = t.TempDir()
	if !portFree(defaultPort) {
		t.Skip("port 3000 is in use here")
	}
	port, err := ensureEnv()
	if err != nil || port != defaultPort {
		t.Fatalf("got %d, %v; want %d", port, err, defaultPort)
	}
	data, _ := os.ReadFile(filepath.Join(dir, ".env"))
	if strings.Contains(string(data), "APP_PORT") {
		t.Fatalf("default port written to .env:\n%s", data)
	}
}

func TestEnvMovesOffABusyPort(t *testing.T) {
	dir = t.TempDir()
	l, err := net.Listen("tcp", "127.0.0.1:3000")
	if err != nil {
		t.Skip("port 3000 already in use, which is the case this test sets up")
	} else {
		defer l.Close()
	}
	port, err := ensureEnv()
	if err != nil || port == defaultPort {
		t.Fatalf("got %d, %v; want a port other than 3000", port, err)
	}
	data, _ := os.ReadFile(filepath.Join(dir, ".env"))
	for _, want := range []string{"APP_PORT=", "APP_URL=http://localhost:"} {
		if !strings.Contains(string(data), want) {
			t.Fatalf(".env lacks %s:\n%s", want, data)
		}
	}
	// A second run reads the port back instead of picking again.
	again, err := ensureEnv()
	if err != nil || again != port {
		t.Fatalf("second run got %d, %v; want %d", again, err, port)
	}
}

func TestEnvReadsAnExistingPort(t *testing.T) {
	dir = t.TempDir()
	os.WriteFile(filepath.Join(dir, ".env"), []byte("MODEL_ACCESS_KEY=x\nAPP_PORT=\"8123\"\n"), 0o600)
	if port, err := ensureEnv(); err != nil || port != 8123 {
		t.Fatalf("got %d, %v; want 8123", port, err)
	}
}

func TestFixPort(t *testing.T) {
	link := "http://localhost:3000/#/setup?code=abc"
	if got := fixPort(link, 3000); got != link {
		t.Fatalf("changed a default-port link: %s", got)
	}
	if got := fixPort(link, 3001); got != "http://localhost:3001/#/setup?code=abc" {
		t.Fatalf("got %s", got)
	}
}

func TestLastLine(t *testing.T) {
	if got := lastLine("warning: something\nhttp://localhost:3000/#/setup?code=x\n"); got != "http://localhost:3000/#/setup?code=x" {
		t.Fatalf("got %q", got)
	}
}

func TestABackupReadsBackAndOldOnesGo(t *testing.T) {
	folder := t.TempDir()
	mine := filepath.Join(folder, "syntext-backup-20260101-000000.tar.gz")
	os.WriteFile(mine, []byte("a person's own"), 0o600)
	for _, day := range []string{"01", "02", "03", "04", "05"} {
		path := filepath.Join(folder, backupPrefix+"202612"+day+"-120000.tar.gz")
		if err := writeArchive(path, map[string][]byte{"./manifest.txt": []byte("m"), "./database.dump": []byte("PGDMP" + day)}); err != nil {
			t.Fatal(err)
		}
	}
	dropOldBackups(folder)
	left, _ := filepath.Glob(filepath.Join(folder, "*"))
	if len(left) != keepBackups+1 {
		t.Fatalf("kept %v", left)
	}
	if _, err := os.Stat(mine); err != nil {
		t.Fatal("removed a backup it did not make")
	}
	got, err := readArchive(filepath.Join(folder, backupPrefix+"20261205-120000.tar.gz"), "./database.dump")
	if err != nil || string(got) != "PGDMP05" {
		t.Fatalf("got %q, %v", got, err)
	}
}
