// Updating without risking the customer's only copy.
//
// The same promises `./syntext update` makes on a server, for people who
// double-click: back up the database before a new version touches it, and if
// the new version does not start, go back to the one that worked, database
// included. Uploaded files are not copied, because an update never changes
// them and they can be many gigabytes.
package main

import (
	"archive/tar"
	"bytes"
	"compress/gzip"
	"encoding/json"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
	"time"
)

const (
	backupPrefix  = "syntext-backup-before-update-"
	keepBackups   = 3
	previousImage = "syntextai-previous:latest"
	failedFile    = ".failed-update"
	schemaQuery   = `psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -At -c "SELECT version_num FROM alembic_version"`
	dumpCommand   = `exec pg_dump --format=custom --no-owner --no-privileges -U "$POSTGRES_USER" -d "$POSTGRES_DB"`
	// Written out first, so a backup that cannot be read changes nothing, and
	// then run as one transaction, so the database is either put back or left.
	restoreCommand = `set -e; trap 'rm -f /tmp/syntext.dump /tmp/syntext.sql' EXIT
cat > /tmp/syntext.dump
pg_restore --no-owner --no-privileges -f /tmp/syntext.sql /tmp/syntext.dump
psql -q -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1 --single-transaction -c "DROP SCHEMA public CASCADE" -c "CREATE SCHEMA public" -f /tmp/syntext.sql >/dev/null`
)

// start brings Syntext up on the image just downloaded. previous is the image
// the install ran until now ("" on a first install) and oldCompose the compose
// file it ran with.
func start(port int, previous string, oldCompose []byte) error {
	next := appImage()
	updating := previous != "" && next != "" && next != previous
	if !updating {
		return up(port, 10*time.Minute)
	}
	if err := exec.Command("docker", "tag", previous, previousImage).Run(); err != nil {
		return fmt.Errorf("Could not keep a copy of the version you have, so nothing was updated: %v", err)
	}
	failedPath := filepath.Join(dir, failedFile)
	if data, _ := os.ReadFile(failedPath); strings.TrimSpace(string(data)) == next {
		fmt.Println("The newest version did not start last time, so Syntext keeps the version you have until there is a newer one.")
		return goBack(port, oldCompose)
	}

	fmt.Println("Backing up your database before the update.")
	backup, schema, err := backupDatabase()
	if err != nil {
		fmt.Printf("The backup did not work, so nothing was updated: %v\n", err)
		return goBack(port, oldCompose)
	}
	fmt.Println("Backup: " + backup)

	upErr := up(port, 5*time.Minute)
	if upErr == nil {
		_ = os.Remove(failedPath)
		return nil
	}
	fmt.Println()
	fmt.Println("The new version did not start. Going back to the one you had.")
	_ = os.WriteFile(failedPath, []byte(next+"\n"), 0o600)
	_ = compose(false, "stop", "app", "worker")
	if now, err := inPostgres(schemaQuery, nil); err != nil || strings.TrimSpace(string(now)) != schema {
		fmt.Println("Putting the database back from the backup.")
		if err := restoreDatabase(backup); err != nil {
			return fmt.Errorf("Could not put the database back: %v\nYour data is safe in %s. Send us this message.", err, backup)
		}
	}
	return goBack(port, oldCompose)
}

// up starts every service and waits until Syntext answers.
func up(port int, limit time.Duration) error {
	fmt.Println("Starting Syntext.")
	if err := compose(true, "up", "-d", "--no-build"); err != nil {
		return fmt.Errorf("Syntext did not start. Run Syntext again; if it fails again, send us the output above.")
	}
	fmt.Print("Waiting for Syntext to answer")
	healthy := waitHealthy(port, limit)
	fmt.Println()
	if !healthy {
		return fmt.Errorf("Syntext did not answer after %d minutes. See what happened with:\n  cd %q && docker compose -f %s logs app", int(limit.Minutes()), dir, composeFile)
	}
	return nil
}

// goBack starts the version the install ran before, from the copy kept of it.
func goBack(port int, oldCompose []byte) error {
	if len(oldCompose) > 0 {
		if err := os.WriteFile(filepath.Join(dir, composeFile), oldCompose, 0o644); err != nil {
			return err
		}
	}
	// The process's own environment wins over .env in Compose.
	os.Setenv("SYNTEXT_IMAGE", previousImage)
	return up(port, 10*time.Minute)
}

// runningImage is the id of the image the app container was made from, whether
// it is running or stopped. "" when there is none yet.
func runningImage() string {
	out, err := composeOutput("ps", "-a", "-q", "app")
	id := strings.Fields(out)
	if err != nil || len(id) == 0 {
		return ""
	}
	return inspect("container", id[0], "{{.Image}}")
}

// keepsCrashing is true once Docker has restarted the app five times: it is not
// slow, it is broken, and waiting longer will not help.
func keepsCrashing() bool {
	out, _ := composeOutput("ps", "-a", "-q", "app")
	id := strings.Fields(out)
	if len(id) == 0 {
		return false
	}
	restarts, err := strconv.Atoi(inspect("container", id[0], "{{.RestartCount}}"))
	return err == nil && restarts >= 5
}

// appImage is the id of the image Compose would start the app from now.
func appImage() string {
	out, err := composeOutput("config", "--format", "json")
	if err != nil {
		return ""
	}
	var config struct {
		Services map[string]struct{ Image string }
	}
	if json.Unmarshal([]byte(out), &config) != nil {
		return ""
	}
	return inspect("image", config.Services["app"].Image, "{{.Id}}")
}

func inspect(kind, name, format string) string {
	out, err := exec.Command("docker", kind, "inspect", "-f", format, name).Output()
	if err != nil {
		return ""
	}
	return strings.TrimSpace(string(out))
}

// inPostgres runs a shell command in the database's own container, where the
// tools match the server and the settings are already there.
func inPostgres(command string, stdin []byte) ([]byte, error) {
	cmd := exec.Command("docker", composeArgs("exec", "-T", "postgres", "sh", "-c", command)...)
	cmd.Dir = dir
	cmd.Stdin = bytes.NewReader(stdin)
	var errors bytes.Buffer
	cmd.Stderr = &errors
	out, err := cmd.Output()
	if err != nil {
		return nil, fmt.Errorf("%v %s", err, strings.TrimSpace(errors.String()))
	}
	return out, nil
}

// backupDatabase writes the database and settings to one dated file, in the
// shape `./syntext restore` reads, and returns its path and the schema version.
func backupDatabase() (path, schema string, err error) {
	if err := compose(false, "up", "-d", "--no-build", "--wait", "postgres"); err != nil {
		return "", "", fmt.Errorf("the database did not start: %v", err)
	}
	version, err := inPostgres(schemaQuery, nil)
	if err != nil {
		return "", "", err
	}
	schema = strings.TrimSpace(string(version))
	dump, err := inPostgres(dumpCommand, nil)
	if err != nil {
		return "", "", err
	}
	if !bytes.HasPrefix(dump, []byte("PGDMP")) {
		return "", "", fmt.Errorf("the database gave no backup")
	}

	stamp := time.Now().Format("20060102-150405")
	files := map[string][]byte{
		"./database.dump": dump,
		"./manifest.txt": []byte(fmt.Sprintf(
			"created=%s\nmade_by=launcher, before an update\nschema_revision=%s\nuploaded_files=not included\n", stamp, schema)),
	}
	if env, err := os.ReadFile(filepath.Join(dir, ".env")); err == nil {
		files["./settings.env"] = env
	}
	folder := filepath.Join(dir, "backups")
	if err := os.MkdirAll(folder, 0o700); err != nil {
		return "", "", err
	}
	path = filepath.Join(folder, backupPrefix+stamp+".tar.gz")
	if err := writeArchive(path, files); err != nil {
		_ = os.Remove(path)
		return "", "", err
	}
	dropOldBackups(folder)
	return path, schema, nil
}

func restoreDatabase(path string) error {
	dump, err := readArchive(path, "./database.dump")
	if err != nil {
		return err
	}
	_, err = inPostgres(restoreCommand, dump)
	return err
}

func writeArchive(path string, files map[string][]byte) error {
	// Settings hold secrets, so nobody else on the computer may read it.
	f, err := os.OpenFile(path, os.O_CREATE|os.O_WRONLY|os.O_TRUNC, 0o600)
	if err != nil {
		return err
	}
	defer f.Close()
	gz := gzip.NewWriter(f)
	archive := tar.NewWriter(gz)
	for name, data := range files {
		if err := archive.WriteHeader(&tar.Header{Name: name, Mode: 0o600, Size: int64(len(data)), ModTime: time.Now()}); err != nil {
			return err
		}
		if _, err := archive.Write(data); err != nil {
			return err
		}
	}
	if err := archive.Close(); err != nil {
		return err
	}
	if err := gz.Close(); err != nil {
		return err
	}
	return f.Sync()
}

func readArchive(path, name string) ([]byte, error) {
	f, err := os.Open(path)
	if err != nil {
		return nil, err
	}
	defer f.Close()
	gz, err := gzip.NewReader(f)
	if err != nil {
		return nil, err
	}
	archive := tar.NewReader(gz)
	for {
		header, err := archive.Next()
		if err != nil {
			return nil, fmt.Errorf("%s is not in %s: %v", name, path, err)
		}
		if header.Name == name {
			var data bytes.Buffer
			_, err := data.ReadFrom(archive)
			return data.Bytes(), err
		}
	}
}

// dropOldBackups keeps the newest few of its own. Backups a person or the
// nightly job made have another name and are never touched.
func dropOldBackups(folder string) {
	made, _ := filepath.Glob(filepath.Join(folder, backupPrefix+"*.tar.gz"))
	sort.Strings(made) // the date is in the name
	for len(made) > keepBackups {
		_ = os.Remove(made[0])
		made = made[1:]
	}
}
