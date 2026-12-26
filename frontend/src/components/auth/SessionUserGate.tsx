import React, { useCallback, useEffect, useState } from "react";
import { Alert, Button, Modal } from "antd";

import { useAuth } from "../../hooks/useAuth";
import {
  clearLocalSession,
  registerUserChangedHandler,
  sessionTakenOver,
  storedUser,
} from "../../services/authSession";
import { STEP_UP_Z_INDEX } from "./StepUpModal";

const Z_INDEX = STEP_UP_Z_INDEX + 100;

/**
 * Tells a tab left open that someone else has signed in in this browser.
 *
 * The session cookie is shared by every tab, so the old tab went on showing
 * the first person's name and draft while everything it sent counted as the
 * second person's. The server now refuses those requests (X-Page-User); this
 * says why, as soon as the other tab signs in or at the first refusal.
 *
 * Staying is allowed because the page may hold text nobody has saved. It can
 * be read and copied, and nothing on it can be saved.
 */
const SessionUserGate: React.FC = () => {
  const { user } = useAuth();
  const [changed, setChanged] = useState(false);
  const [staying, setStaying] = useState(false);

  useEffect(() => {
    // Signed out here, or signed in afresh: this page is up to date again.
    setChanged(false);
    setStaying(false);
    if (!user?.id) return;
    const onStorage = (e: StorageEvent) => {
      if (e.key !== "user" || !e.newValue) return;
      const takenOver = sessionTakenOver();
      setChanged(takenOver);
      if (!takenOver) setStaying(false);
    };
    window.addEventListener("storage", onStorage);
    registerUserChangedHandler(() => setChanged(true));
    return () => {
      window.removeEventListener("storage", onStorage);
      registerUserChangedHandler(null);
    };
  }, [user?.id]);

  const reload = useCallback(() => {
    // The server says the session is someone else's but this browser has only
    // the old name stored: loaded again as that name, every page would end up
    // back here. Ask for a sign-in instead.
    if (!sessionTakenOver()) clearLocalSession();
    window.location.reload();
  }, []);

  if (!changed || !user) return null;

  const mine = user.full_name || user.username;
  const theirs = (sessionTakenOver() && storedUser()?.full_name) || "ผู้ใช้คนอื่น";

  if (staying) {
    return (
      <Alert
        type="error"
        banner
        title={`หน้านี้เป็นของ ${mine} แต่ตอนนี้ ${theirs} เข้าระบบอยู่ — อ่านและคัดลอกได้ แต่บันทึกจากหน้านี้ไม่ได้`}
        action={
          <Button size="small" danger onClick={reload}>
            โหลดหน้าใหม่
          </Button>
        }
        style={{ position: "fixed", top: 0, left: 0, right: 0, zIndex: Z_INDEX }}
      />
    );
  }

  return (
    <Modal
      open
      title="มีผู้ใช้คนอื่นเข้าระบบในเบราว์เซอร์นี้"
      zIndex={Z_INDEX}
      closable={false}
      keyboard={false}
      maskClosable={false}
      footer={[
        <Button key="stay" onClick={() => setStaying(true)}>
          อยู่หน้านี้ก่อน เพื่อคัดลอกข้อความ
        </Button>,
        <Button key="reload" type="primary" onClick={reload}>
          โหลดหน้าใหม่
        </Button>,
      ]}
    >
      <p>
        หน้านี้เปิดไว้โดย <b>{mine}</b> แต่ตอนนี้ <b>{theirs}</b> เข้าระบบอยู่จากอีกแท็บหนึ่ง
      </p>
      <p style={{ marginBottom: 0 }}>
        ระบบจะไม่บันทึกอะไรจากหน้านี้ เพื่อไม่ให้งานถูกบันทึกเป็นชื่อคนอื่น
      </p>
    </Modal>
  );
};

export default SessionUserGate;
