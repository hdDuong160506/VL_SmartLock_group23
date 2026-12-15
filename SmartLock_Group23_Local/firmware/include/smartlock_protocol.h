#ifndef SMARTLOCK_PROTOCOL_H
#define SMARTLOCK_PROTOCOL_H

#include <cstddef>
#include <cstdint>
#include <cstring>

namespace smartlock {

constexpr uint8_t PROTOCOL_VERSION = 1;
constexpr uint64_t MAX_FUTURE_SKEW_MS = 1000ULL;
constexpr uint64_t MIN_COMMAND_TTL_MS = 1ULL;
constexpr uint64_t MAX_COMMAND_TTL_MS = 8000ULL;
constexpr uint64_t SERVO_COOLDOWN_MS = 750ULL;
constexpr uint64_t DENY_CADENCE_MS = 750ULL;

constexpr size_t MIN_REQUEST_ID_LEN = 24;
constexpr size_t MAX_REQUEST_ID_LEN = 32;
constexpr size_t SESSION_ID_LEN = 32;

enum class Command {
  Lock,
  Unlock,
  Deny,
  Invalid
};

enum class Decision {
  Accept,
  InvalidCommand,
  UnknownSource,
  UnauthorizedSource,
  SessionMismatch,
  FutureIssued,
  InvalidDeadline,
  Expired,
  DoorOpen,
  Cooldown
};

inline bool isLowerHexChar(char c) {
  return (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f');
}

inline bool validLowerHex(const char* value, size_t minLen, size_t maxLen) {
  if (value == nullptr) {
    return false;
  }
  size_t len = 0;
  while (value[len] != '\0') {
    if (len >= maxLen || !isLowerHexChar(value[len])) {
      return false;
    }
    ++len;
  }
  return len >= minLen;
}

inline Command parseCommand(const char* raw) {
  if (raw == nullptr) {
    return Command::Invalid;
  }
  if (std::strcmp(raw, "LOCK") == 0) {
    return Command::Lock;
  }
  if (std::strcmp(raw, "UNLOCK") == 0) {
    return Command::Unlock;
  }
  if (std::strcmp(raw, "DENY") == 0) {
    return Command::Deny;
  }
  return Command::Invalid;
}

inline bool validRequestId(const char* requestId) {
  return validLowerHex(requestId, MIN_REQUEST_ID_LEN, MAX_REQUEST_ID_LEN);
}

inline bool validSessionId(const char* sessionId) {
  return validLowerHex(sessionId, SESSION_ID_LEN, SESSION_ID_LEN);
}

inline bool isValidSource(const char* source) {
  if (source == nullptr) {
    return false;
  }
  return std::strcmp(source, "web") == 0 ||
         std::strcmp(source, "rfid") == 0 ||
         std::strcmp(source, "face") == 0;
}

inline Decision checkCommand(Command command,
                             const char* source,
                             const char* session,
                             const char* currentSession,
                             uint64_t issued,
                             uint64_t expires,
                             uint64_t now,
                             bool doorClosed,
                             bool coolingDown) {
  if (command == Command::Invalid) {
    return Decision::InvalidCommand;
  }

  if (!isValidSource(source)) {
    return Decision::UnknownSource;
  }

  if (command == Command::Lock && std::strcmp(source, "web") != 0) {
    return Decision::UnauthorizedSource;
  }

  if (command == Command::Deny && std::strcmp(source, "rfid") != 0) {
    return Decision::UnauthorizedSource;
  }

  if (session == nullptr || currentSession == nullptr ||
      currentSession[0] == '\0' || std::strcmp(session, currentSession) != 0) {
    return Decision::SessionMismatch;
  }

  if (issued > now && (issued - now) > MAX_FUTURE_SKEW_MS) {
    return Decision::FutureIssued;
  }

  if (expires <= issued) {
    return Decision::InvalidDeadline;
  }

  const uint64_t ttl = expires - issued;
  if (ttl < MIN_COMMAND_TTL_MS || ttl > MAX_COMMAND_TTL_MS) {
    return Decision::InvalidDeadline;
  }

  if (now >= expires) {
    return Decision::Expired;
  }

  if (command == Command::Lock || command == Command::Unlock) {
    if (!doorClosed) {
      return Decision::DoorOpen;
    }
    if (coolingDown) {
      return Decision::Cooldown;
    }
  }

  return Decision::Accept;
}

inline const char* decisionReason(Decision decision) {
  switch (decision) {
    case Decision::Accept:
      return "ok";
    case Decision::InvalidCommand:
      return "invalid_command";
    case Decision::UnknownSource:
      return "unknown_source";
    case Decision::UnauthorizedSource:
      return "unauthorized_source";
    case Decision::SessionMismatch:
      return "session_mismatch";
    case Decision::FutureIssued:
      return "future_issued";
    case Decision::InvalidDeadline:
      return "invalid_deadline";
    case Decision::Expired:
      return "expired";
    case Decision::DoorOpen:
      return "door_open";
    case Decision::Cooldown:
      return "cooldown";
  }
  return "invalid_command";
}

inline bool isPrivateRfc1918Ipv4(const char* host) {
  if (host == nullptr || host[0] == '\0') {
    return false;
  }

  unsigned int octets[4] = {0, 0, 0, 0};
  int octetIndex = 0;
  const char* p = host;

  while (octetIndex < 4) {
    if (*p < '0' || *p > '9') {
      return false;
    }
    const char firstDigit = *p;
    unsigned int val = 0;
    int digits = 0;

    while (*p >= '0' && *p <= '9') {
      val = val * 10U + static_cast<unsigned int>(*p - '0');
      ++digits;
      ++p;
      if (digits > 3 || val > 255U) {
        return false;
      }
    }

    if (digits > 1 && firstDigit == '0') {
      return false;
    }

    octets[octetIndex] = val;
    ++octetIndex;

    if (octetIndex < 4) {
      if (*p != '.') {
        return false;
      }
      ++p;
    }
  }

  if (*p != '\0') {
    return false;
  }

  // RFC1918 ranges: 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16
  if (octets[0] == 10U) {
    return true;
  }
  if (octets[0] == 172U && octets[1] >= 16U && octets[1] <= 31U) {
    return true;
  }
  if (octets[0] == 192U && octets[1] == 168U) {
    return true;
  }
  return false;
}

template <size_t Capacity>
class ReplayCache {
 public:
  struct Entry {
    bool used;
    char requestId[MAX_REQUEST_ID_LEN + 1];
    uint64_t acceptedAtMs;
    uint64_t expiresAtMs;
  };

  ReplayCache() { clear(); }

  void clear() {
    for (size_t i = 0; i < Capacity; ++i) {
      entries_[i].used = false;
      entries_[i].requestId[0] = '\0';
      entries_[i].acceptedAtMs = 0;
      entries_[i].expiresAtMs = 0;
    }
  }

  bool contains(const char* requestId) const {
    if (requestId == nullptr || requestId[0] == '\0') {
      return false;
    }
    for (size_t i = 0; i < Capacity; ++i) {
      if (entries_[i].used && std::strcmp(entries_[i].requestId, requestId) == 0) {
        return true;
      }
    }
    return false;
  }

  bool record(const char* requestId,
              uint64_t now,
              uint64_t expiresAtMs,
              uint64_t protectWindowMs) {
    if (!validRequestId(requestId) || contains(requestId)) {
      return false;
    }

    size_t targetSlot = Capacity;
    uint64_t oldestExpiry = 0;

    for (size_t i = 0; i < Capacity; ++i) {
      if (!entries_[i].used) {
        targetSlot = i;
        break;
      }
      if (!isLive(entries_[i], now, protectWindowMs)) {
        if (targetSlot == Capacity || entries_[i].expiresAtMs < oldestExpiry) {
          targetSlot = i;
          oldestExpiry = entries_[i].expiresAtMs;
        }
      }
    }

    if (targetSlot == Capacity) {
      // Never evict a still-live or cooldown-protected entry.
      return false;
    }

    entries_[targetSlot].used = true;
    const size_t idLen = std::strlen(requestId);
    std::memcpy(entries_[targetSlot].requestId, requestId, idLen + 1);
    entries_[targetSlot].acceptedAtMs = now;
    entries_[targetSlot].expiresAtMs = expiresAtMs;
    return true;
  }

 private:
  static bool isLive(const Entry& entry, uint64_t now, uint64_t protectWindowMs) {
    if (now < entry.expiresAtMs) {
      return true;
    }
    if (now < entry.acceptedAtMs) {
      return true;
    }
    return (now - entry.acceptedAtMs) < protectWindowMs;
  }

  Entry entries_[Capacity];
};

}  // namespace smartlock

#endif  // SMARTLOCK_PROTOCOL_H
