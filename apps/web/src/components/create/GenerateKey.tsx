/** "Generate a key": the pair is made in the browser, the public key added to the account and the
 *  private key downloaded, again on request while the page is open. Nothing where the browser
 *  cannot do it. */

import type { SshKeyOut } from "@superdl/api-client";
import { space } from "@superdl/ui";
import { Alert, App, Button, Space, Typography } from "antd";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import { useAddSshKey } from "../../api/mutations";
import { HelpLink } from "../../features/help/HelpLink";
import { canGenerateSshKey, generateSshKey } from "../../lib/sshKey";

interface KeyFile {
  name: string;
  content: string;
}

function keyName(now: Date): string {
  const pad = (n: number) => String(n).padStart(2, "0");
  const day = `${now.getFullYear()}${pad(now.getMonth() + 1)}${pad(now.getDate())}`;
  return `ssh-key-${day}-${pad(now.getHours())}${pad(now.getMinutes())}${pad(now.getSeconds())}`;
}

function download(file: KeyFile): void {
  const url = URL.createObjectURL(new Blob([file.content], { type: "application/octet-stream" }));
  const a = document.createElement("a");
  a.href = url;
  a.download = file.name;
  a.click();
  URL.revokeObjectURL(url);
}

export function GenerateKey({ offered, onAdded }: { offered: boolean; onAdded?: (key: SshKeyOut) => void }) {
  const { t } = useTranslation();
  const { message } = App.useApp();
  const [supported, setSupported] = useState(false);
  const [generating, setGenerating] = useState(false);
  const [file, setFile] = useState<KeyFile | null>(null);
  const { mutateAsync: addKey } = useAddSshKey();

  useEffect(() => {
    let live = true;
    void canGenerateSshKey().then((ok) => {
      if (live) setSupported(ok);
    });
    return () => {
      live = false;
    };
  }, []);

  const generate = async () => {
    setGenerating(true);
    try {
      const name = keyName(new Date());
      const pair = await generateSshKey(name).catch(() => null);
      if (!pair) {
        message.error(t("sshKey.failed"));
        return;
      }
      const added = await addKey({ name, public_key: pair.publicKey }).catch(() => null);
      if (!added) return;
      const saved = { name: `${name}.pem`, content: pair.privateKey };
      setFile(saved);
      download(saved);
      onAdded?.(added);
    } finally {
      setGenerating(false);
    }
  };

  return (
    <>
      {offered && supported && (
        <Space size={space.md} align="center" wrap>
          <Button loading={generating} onClick={() => void generate()}>
            {t("sshKey.generate")}
          </Button>
          <Typography.Text type="secondary">{t("sshKey.generateNote")}</Typography.Text>
        </Space>
      )}
      {file && (
        <Alert
          type="info"
          showIcon
          title={t("sshKey.downloaded", { file: file.name })}
          description={
            <>
              {t("sshKey.keepIt")}
              {" · "}
              <HelpLink topic="connect" anchor="generate-key">
                {t("sshKey.howToUse")}
              </HelpLink>
            </>
          }
          action={
            <Button size="small" onClick={() => download(file)}>
              {t("sshKey.downloadAgain")}
            </Button>
          }
        />
      )}
    </>
  );
}
