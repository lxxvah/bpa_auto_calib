#pragma once

#ifndef DOXYGEN_SHOULD_SKIP_THIS
#if defined(WIN32)
#ifdef WHALETEQ_API

#else
#define WHALETEQ_API extern "C" __declspec(dllimport)
#endif
#elif defined(LINUX)
#define WHALETEQ_API extern "C"
#endif
#endif

#define BP_RAW_DATA_MMHG_LENGTH 360
#define BP_RAW_DATA_KPA_LENGTH 479

/// \enum BPAStatus
/// \brief Status for each test
typedef enum {
    Idle,          //!< idle status
    Wait,          //!< wait status
    Busy,          //!< busy status
    Stable,        //!< pressure stable status
    Finish,        //!< finish test status, can get test result
} BPAStatus;

/// \enum BPAPressureUnit
typedef enum {
    MmHg,          //!< mmHg
    KPa            //!< kPa
} BPAPressureUnit;

/// \enum BPMethodType
/// \brief Blood pressure test method
typedef enum {
    Default,       //!< default, use ::BPCommon
    Linear         //!< linear, use ::BPEnvelopeCustomized
} BPMethodType;

/// \enum BPAValve
/// \brief use ::BPAEnableAirPort to turn on/off
typedef enum {
    Port1,         //!< port 1
    Port2,         //!< port 2
    FastValve = 3, //!< fast deflated valve
    SlowValve      //!< slow deflated valve
} BPAValve;

/// \anchor structMODEL_INFORMATION
/// \brief Define a structure of the device model; for C code, you can get the serial number by the format: 
///        ("W%c%c%02X%02X-%02d%04d", ProductName[0], ProductName[1], GenerationNumber, ModelNumber, Year, SerialNumber)
typedef struct {
    char            ProductName[2];
    unsigned char   GenerationNumber;
    unsigned char   ModelNumber;
    int             Year;               //!< 0x11 = 2017
    int             SerialNumber;       //!< device serial number	
} MODEL_INFORMATION;

/// \anchor structHW_INFORMATION
/// \brief Define a structure of device hw and fw information
/// \details <B>FW version:</B> x.y (ex: version 1.2.0)\n
///          <B>HW version:</B> x.y (ex: version 6.1)
typedef struct {
    int          FWMajorVersion;    //!< FW main version
    int          FWMinorVersion;    //!< FW sub version
    int          FWBuildVersion;    //!< FW build version
    int          HWMajorVersion;    //!< HW main version
    int			 HWMinorVersion;    //!< HW sub version
} HW_INFORMATION;

/// \anchor structBPCommon
/// \brief Define a structure of blood pressure test ::BPMethodType default parameters
/// \details systolic always larger than diastolic
typedef struct {
    BPMethodType MethodType;       //!< ::BPMethodType
    double Systolic;               //!< Unit: mmHg or kPa. The value is 25~300 as mmHg, 3.3~39.9 as kPa
    double Diastolic;              //!< Unit: mmHg or kPa. The value is 10~250 as mmHg, 1.3~33.3 as kPa
    unsigned int HeartRate;        //!< Unit: BPM. The value is 30~300 BPM.
    double PulseVolume;            //!< Unit: ml. The value is 0.1~2.0 ml as heart rate lower or equal 150 BPM. 0.1~1.0 ml as heart rate higher 150 BPMM.
    double EnvelopSystolic;        //!< Unit: mmHg or kPa. The value is -20~20 as mmHg, -2.6~2.6 as kPa.
    double EnvelopDiastolic;       //!< Unit: mmHg or kPa. The value is -20~20 as mmHg, -2.6~2.6 as kPa.
} BPCommon;

/// \anchor structureBPEnvelopeCustomized
/// \brief Define a structure of blood pressure test ::BPMethodType Linear parameters
/// \details the range of each points : SettingPoint2 > StartPressure > Header.Systolic > MeanArterialPressure2 > MeanArterialPressure1 > \n
///          Header.Diastolic > EndPressure > SettingPoint1
typedef struct {
    BPCommon Header;                //!< ::BPCommon
    // x-axis
    double SettingPoint2;           //!< Unit: mmHg or kPa. The value is 0~299 as mmHg, 0~39.8 as kPa.
    double StartPressure;           //!< Unit: mmHg or kPa. The value is 0~299 as mmHg, 0~39.8 as kPa.
    double MeanArterialPressure2;   //!< Unit: mmHg or kPa. The value is 0~299 as mmHg, 0~39.8 as kPa.
    double MeanArterialPressure1;   //!< Unit: mmHg or kPa. The value is 0~299 as mmHg, 0~39.8 as kPa.
    double EndPressure;             //!< Unit: mmHg or kPa. The value is 0~299 as mmHg, 0~39.8 as kPa.
    double SettingPoint1;           //!< Unit: mmHg or kPa. The value is 0~299 as mmHg, 0~39.8 as kPa.
    // y-axis
    int SystolicRate;               //!< 0 ~ 100 as precent.
    int MeanAriterialRate1;         //!< 0 ~ 100 as precent.
    int MeanAriterialRate2;         //!< 0 ~ 100 as precent.
    int DiastolicRate;              //!< 0 ~ 100 as precent.
    int OffsetRate;                 //!< 0 ~ 100 as precent.
} BPEnvelopeCustomized;

/// \fn ConnectedCallback
/// \brief Called when the device is connected or disconnected
/// \param[in] connected    true if connected; otherwise, it's false
typedef void (*ConnectedCallback) (bool connected);

/// \fn SamplingCallback
/// \attention A call back function should save the data and return immediately. \n
/// You can use PostMessage (WinAPI)/BeginInvoke (c#) instead of SendMessage (WinAPI)/Invoke (c#) \n 
/// to process the data, or use timer to periodically process the data.
typedef void (*SamplingCallback) (double data);

/// \fn StaticPressureExCallback
/// \brief Called back with static pressure data
/// \param[in] status     ::BPAStatus
/// \param[in] waitTime   if status get BPAStatus.Wait, will get how much time need to be waited
/// \param[in] index      reserve. will always set to zero.
typedef void (*StaticPressureExCallback) (BPAStatus status, double waitTime, int index);

/// \fn BPTestCallback
/// \brief Called back with blood pressure data
/// \param[in] status          ::BPAStatus
/// \param[in] peakPressure    the peak pressure of the test result
/// \param[in] inflatableTime  the inflatable time of the test result
/// \param[in] deflationTime   the deflation time of the test result
/// \param[in] totalTime       the total time of the test result
typedef void (*BPTestCallback) (BPAStatus status, double peakPressure, double inflatableTime, double deflationTime, double totalTime);

/// \fn LeakageTestCallback
/// \brief Called back with leak test data or leak calibration data
/// \param[in] status           ::BPAStatus
/// \param[in] waitTime         if status get BPAStatus.Wait, will get how much time need to wait
/// \param[in] leakage          leak rate of the test result or leak calibration rate of the leak calibration result
/// \param[in] calibrationPass  true as leak calibration pass, false as leak calibration fail and leakage will be 0
typedef void (*LeakageTestCallback) (BPAStatus status, double waitTime, double leakage, int calibrationPass);

/// \fn OverpressureTestCallback
/// \brief Called back with overpressure test data
/// \param[in] status           ::BPAStatus
/// \param[in] waitTime         if status get BPAStatus.Wait, will get how much time need to wait
/// \param[in] peakPressure    the peak pressure of the test result
/// \param[in] inflatableTime  the inflatable time of the test result
/// \param[in] deflationTime   the deflation time of the test result
/// \param[in] totalTime       the total time of the test result
/// \param[in] overTime        
/// \param[in] over10Time
typedef void (*OverpressureTestCallback) (BPAStatus status, double waitTime, double peakPressure, double inflatableTime, double deflationTime, double totalTime, double overTime, double over10Time);

///
/// Initialization
///
/// \brief During initialization, it will try to connect a device. DON'T call this function when you already call ::BPAConnect.
/// 
/// \details If a device is found,
/// the cb function will be called. After then, if a device is disconnected,
/// the cb will be called again to notify the disconnection event. 
///
/// \param[in] cb  a callback function ::ConnectedCallback to notify the connection or disconnection event
///
WHALETEQ_API
bool
BPAInit (
    ConnectedCallback cb
);

///
/// Connect the device and init
///
/// \brief Do init and connect to device. If call this function to connect to BPA700. DON'T call ::BPAInit again.
/// \param[in] portNumber            Device COM port number; -1 means the port number is automatically selected
/// \param[in] millisecondsTimeout   Connection timeout; the number of milliseconds to connect, or -1 to wait indefinitely.
/// \return true if the device is connected; false if the time-out interval elapsed and 
///         the device is still not connected
///
WHALETEQ_API
bool
BPAConnect (
    unsigned int portNumber,
    unsigned int millisecondsTimeout
);

///
/// \brief Clean up library resource
///
/// \return No return value.
///
WHALETEQ_API
void
BPAFree (
    void
);

///
/// Device Configurations
///
/// \brief Get device information (main module)
/// \param[out] modelInfo     A pointer to a ::MODEL_INFORMATION structure
///
/// \return true if success; otherwise, it's false
///
WHALETEQ_API
bool
BPAGetDeviceInformation (
    MODEL_INFORMATION *modelInfo
);

///
/// \brief Get device FW/HW information
/// \param[out] hwlInfo     A pointer to a ::HW_INFORMATION structure
///
/// \return true if success; otherwise, it's false
///
WHALETEQ_API
bool
BPAGetHWInformation (
    HW_INFORMATION *hwInfo
);

///
/// \brief Get device serial number
///
/// \return a null-terminated string of serial number text; DO NOT free the returned string
///
WHALETEQ_API
char *
BPAGetSerialNumber (
    void
);

/// 
/// \brief Pressure set to zero
/// 
/// \param[in] enable or not
/// 
/// \return true if success; otherwise, it's false
/// 
WHALETEQ_API
bool
BPARebaseZero (
    bool enable
);

///
/// \brief Start pressure sampling
///
/// \param[in] cb a call back function to receive the sampling data
///
/// \return true if success; otherwise, it's false
///
WHALETEQ_API
bool
BPAStartSampling (
    SamplingCallback cb
);

///
/// \brief Stop sampling and reset all sampling mode; later, users need to call BPAStartSampling again to restart the sampling mode
/// 
WHALETEQ_API
void
BPAStopSampling (
    void
);

///
/// \brief Get sampling rate
///
/// \return sample rate
///
WHALETEQ_API
int
BPAGetSampleRate (
    void
);


///
/// \brief Set each valve on/off
/// \details Set each valve on/off before start the test.
/// 
/// Need to call one of the test function (::BPARunStaticPressure or ::BPARunBPTest or ::BPARunLeakageTest or ::BPARunOverpressureTest) to actually switch to the air port status.
///
/// \param[in] portNumber    @ref BPAValve
/// \param[in] onOff         true as turn on, false as turn off
///
WHALETEQ_API
bool
BPAEnableAirPort (
    int portNumber,
    bool onOff
);

///
/// \brief Switch to adult mode
/// \details Only adult or neonatal mode
/// 
/// \param[in] enable       true: set to adult mode, false: set to neonatal mode
/// 
WHALETEQ_API
bool
BPASwitchToAdultMode (
    bool enable
);

///
/// \brief Switch to 500 ml air reservoir
/// \details Only 500 ml or 100 ml
/// 
/// \param[in] enable       true: set to 500 ml, false: set to 100 ml
/// 
WHALETEQ_API
bool
BPASwitchTo500mlMode (
    bool enable
);

///
/// \brief Get current air reservoir setting
/// 
/// \return true: 500 ml, false: 100 ml
WHALETEQ_API
bool
BPAIs500mlMode (
    void
);

/// 
/// \brief Stop the current test process
///
WHALETEQ_API
bool
BPAStopTest (
    void
);

///
/// \brief Get wait stable time when test callback receive ::BPAStatus Wait
/// \details if using BPA inflation on preivous test, current test need to wait \n
/// 0~10 seconds, wait time depand on how high pressure preivous test inflated
///
WHALETEQ_API
int
BPAGetWaitStableTime (
    void
);


///
/// \brief Static pressure test
///
/// \param[in] pressure   static pressure value, make sure which pressure unit setting; The value is 20~400 as mmHg, 2.7~53.3 as kPa.
/// \param[in] time       stable time in second;  The value is 0~999 seconds.
/// \param[in] cb         a call back to get test result
/// \param[in] inflation  true as BPA inflation, false as other device inflation
///
/// \return true if success; otherwise, it's false
///
WHALETEQ_API
bool
BPARunStaticPressure (
    double pressure,
    int time,
    StaticPressureExCallback cb,
    bool inflation
);

///
/// \brief Blood pressure test
///
/// \details Use ::BPMethodType method, use different parameter stucture
/// \param[in] envelope   parameters ::BPCommon for default method; ::BPEnvelopeCustomized for linear method
/// \param[in] cb         a call back to get test result
///
/// \return true if success; otherwise, it's false
///
WHALETEQ_API
bool
BPARunBPTest (
    void *envelope,
    BPTestCallback cb
);

///
/// \brief Get current leak calibration rate
///
/// \param[out] leak calibration rate
///
/// \return true if success; otherwise, it's false
///
WHALETEQ_API
bool
BPAGetLeakageCalibrationRate (
    double *calibrationRate
);

///
/// \brief Leak calibration
///
/// \param[in] pressure  target pressure to test its leak calibration rate
/// \param[in] cb        a call back to get test result
///
/// \return true if success; otherwise, it's false
///
WHALETEQ_API
bool
BPARunLeakageCalibration (
    double pressure,
    LeakageTestCallback cb
);

///
/// \brief Leak test
///
/// \param pressure          target pressure
/// \param calibrationRate   leak calibration rate corresponding to target pressure
/// \param cb                a call back to get test result
///
/// \return true if success; otherwise, it's false
///
WHALETEQ_API
bool
BPARunLeakageTest (
    double pressure,
    int time,
    double calibrationRate,
    LeakageTestCallback cb
);

///
/// \brief Overpressure test
///
/// \param[in] inflation   true as BPA inflate, false as other device inflate
/// \param[in] pressure    target pressure
/// \param[in] threshold1 
/// \param[in] threshold2
/// \param[in] cb          a call back to get test result
///
/// \return true if success; otherwise, it's false
///
WHALETEQ_API
bool
BPARunOverpressureTest (
    bool inflation,
    double pressure,
    double threshold1,
    double threshold2,
    OverpressureTestCallback cb
);

///
/// \brief Set pressure unit. 0:mmHg, 1:KPa
///
/// \details This function will first stop sampling, then switch to the pressure unit, finaly will start sampling
/// \param[in] unit ::BPAPressureUnit
///
/// \return true if success; otherwise, it's false
///
WHALETEQ_API
bool
BPASetPressureUnit (
    int unit
);

///
/// Get device current pressure unit
///
/// \return  ::BPAPressureUnit, -1:fail
///
WHALETEQ_API
int
BPAGetPressureUnit (
    void
);

//
// DLL Version
//
/// Get DLL file version
/// \return The version SDK version.
WHALETEQ_API
const char*
BPAGetVersion (
    void
);
