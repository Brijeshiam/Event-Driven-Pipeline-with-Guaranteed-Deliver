import React, { useEffect, useState } from 'react';
import { motion } from 'framer-motion';

export default function CustomCursor() {
  const [mousePosition, setMousePosition] = useState({ x: 0, y: 0 });

  useEffect(() => {
    const updateMousePosition = (e) => {
      setMousePosition({ x: e.clientX, y: e.clientY });
    };

    window.addEventListener('mousemove', updateMousePosition);

    return () => {
      window.removeEventListener('mousemove', updateMousePosition);
    };
  }, []);

  return (
    <>
      {/* Primary Dot */}
      <motion.div
        className="fixed top-0 left-0 w-2 h-2 bg-[var(--accent-emerald)] rounded-full pointer-events-none z-[9999]"
        style={{
          boxShadow: '0 0 10px var(--accent-emerald)',
        }}
        animate={{
          x: mousePosition.x - 4, // offset by half width
          y: mousePosition.y - 4, // offset by half height
        }}
        transition={{
          type: 'tween',
          ease: 'linear',
          duration: 0
        }}
      />
      {/* Trailing Ring */}
      <motion.div
        className="fixed top-0 left-0 w-8 h-8 border border-[var(--accent-emerald)] rounded-full pointer-events-none z-[9998]"
        animate={{
          x: mousePosition.x - 16,
          y: mousePosition.y - 16,
        }}
        transition={{
          type: 'spring',
          damping: 20,
          stiffness: 150,
          mass: 0.5
        }}
      />
    </>
  );
}
